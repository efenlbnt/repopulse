"""In-memory background jobs and result cache for the HTTP API.

One job per analysis key ``(owner, repo, since)`` (owner/repo case-insensitive). Finished
jobs - their report or error - are kept for ``ttl_seconds`` and then dropped, so memory
stays bounded. At most ``max_concurrent`` analyses run at once; the rest wait as
``pending``.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from repopulse.api.models import JobStatus
from repopulse.github import AuthenticationError, GitHubError, RateLimited, RepoNotFound
from repopulse.report import AnalysisReport

logger = logging.getLogger(__name__)

type Since = int | datetime
"""Analysis window: a number of days or an aware start datetime (see ``parse_since``)."""
type Runner = Callable[[], Awaitable[AnalysisReport]]


@dataclass(frozen=True, slots=True)
class JobError:
    """Client-safe description of a failed analysis (no exception text, no token).

    ``retry_at`` is when GitHub's rate limit resets, if known.
    """

    status_code: int
    detail: str
    retry_at: datetime | None = None


@dataclass(slots=True)
class Job:
    """One background analysis; ``finished_at`` is a :func:`time.monotonic` timestamp."""

    id: str
    owner: str
    repo: str
    since: Since
    status: JobStatus = JobStatus.PENDING
    report: AnalysisReport | None = None
    error: JobError | None = None
    finished_at: float | None = None

    @property
    def key(self) -> tuple[str, str, Since]:
        return _key(self.owner, self.repo, self.since)


def _key(owner: str, repo: str, since: Since) -> tuple[str, str, Since]:
    return owner.lower(), repo.lower(), since


def describe_error(exc: Exception) -> JobError:
    """Map an analysis failure to an HTTP status and a fixed, safe message.

    Must be called from an ``except`` block (unexpected errors are logged with traceback).
    """
    if isinstance(exc, RepoNotFound):
        return JobError(404, f"Repository '{exc.owner}/{exc.repo}' was not found.")
    if isinstance(exc, RateLimited):
        return JobError(
            503, "GitHub API rate limit exceeded; try again later.", retry_at=exc.reset_at
        )
    if isinstance(exc, AuthenticationError):
        logger.error("GitHub rejected the server's GITHUB_TOKEN")
        return JobError(503, "The server cannot access the GitHub API; try again later.")
    if isinstance(exc, GitHubError):
        logger.warning("GitHub request failed: %s", exc.message)
        return JobError(502, "GitHub API request failed; try again later.")
    logger.exception("Analysis failed unexpectedly")
    return JobError(500, "Internal error while analyzing the repository.")


class JobStore:
    """Creates, runs and expires analysis jobs.

    Create it inside the app (no event loop is needed until :meth:`start`); call
    :meth:`aclose` on shutdown to cancel running jobs.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float,
        max_concurrent: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._jobs: dict[str, Job] = {}
        self._by_key: dict[tuple[str, str, Since], str] = {}
        # Strong references: the event loop keeps only weak ones to running tasks.
        self._tasks: set[asyncio.Task[None]] = set()

    def get(self, job_id: str) -> Job | None:
        """Return the job with this id, or ``None`` if it is unknown or expired."""
        self._purge()
        return self._jobs.get(job_id)

    def find(self, owner: str, repo: str, since: Since) -> Job | None:
        """Return the current job for this analysis (in any state), or ``None``."""
        self._purge()
        job_id = self._by_key.get(_key(owner, repo, since))
        return None if job_id is None else self._jobs[job_id]

    def forget(self, job: Job) -> None:
        """Detach ``job`` from its key so the next request starts a new analysis.

        ``get(job.id)`` keeps working until the job expires.
        """
        if self._by_key.get(job.key) == job.id:
            del self._by_key[job.key]

    def start(self, owner: str, repo: str, since: Since, run: Runner) -> Job:
        """Start ``run()`` in the background as a new job for this analysis.

        Does not deduplicate: callers check :meth:`find` first and reuse an existing job.
        """
        job = Job(id=uuid.uuid4().hex, owner=owner, repo=repo, since=since)
        self._jobs[job.id] = job
        self._by_key[job.key] = job.id
        task = asyncio.create_task(self._run(job, run))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    async def aclose(self) -> None:
        """Cancel all running jobs and wait for them to finish."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, job: Job, run: Runner) -> None:
        try:
            async with self._semaphore:
                job.status = JobStatus.RUNNING
                job.report = await run()
                job.status = JobStatus.DONE
        except Exception as exc:
            job.error = describe_error(exc)
            job.status = JobStatus.FAILED
        finally:
            job.finished_at = self._clock()

    def _purge(self) -> None:
        now = self._clock()
        expired = [
            job
            for job in self._jobs.values()
            if job.finished_at is not None and now - job.finished_at >= self._ttl
        ]
        for job in expired:
            del self._jobs[job.id]
            self.forget(job)
