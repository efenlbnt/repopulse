"""Async GitHub REST API client.

Features: token auth, ``Link`` header pagination, ``since`` filtering, rate-limit tracking
and waiting, a concurrency semaphore and ETag-based response caching (see
:mod:`repopulse.cache.base` for the cache contract).
"""

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Iterator
from contextlib import aclosing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Any, Literal, NamedTuple, Self

import httpx
from pydantic import ValidationError

from repopulse import __version__
from repopulse.cache.base import CachedResponse, NullCache, ResponseCache
from repopulse.config import Settings
from repopulse.github.errors import AuthenticationError, GitHubError, RateLimited, RepoNotFound
from repopulse.github.responses import MAX_RESPONSE_PAGES, first_external_at, most_recent
from repopulse.models import (
    Commit,
    Contributor,
    Issue,
    IssueResponse,
    PullRequest,
    PullRequestResponse,
    Release,
    Repo,
    RepoSnapshot,
    User,
)
from repopulse.progress import ProgressCallback, ProgressEvent, Stage

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.github.com"
PER_PAGE = 100
MAX_CONTRIBUTORS = 500
"""Upper bound on fetched contributors (5 pages); enough for bus-factor style metrics."""
MAX_RATE_LIMIT_RETRIES = 3
"""How many times one request is retried after a rate-limit wait before giving up."""
DEFAULT_SECONDARY_WAIT_SECONDS = 60.0
"""Wait used for a secondary rate limit without ``Retry-After`` (per GitHub docs)."""

_NEXT_LINK_RE = re.compile(r'<([^>]+)>\s*;\s*rel="?next"?')

Clock = Callable[[], datetime]
Sleep = Callable[[float], Awaitable[None]]
RateLimitWaitCallback = Callable[[float, str], None]
"""Called as ``callback(wait_seconds, reason)`` right before the client sleeps."""


def _is_bot(user: User | None) -> bool:
    """True for bot accounts; a ``None`` user (deleted account) is not a bot."""
    return user is not None and user.is_bot


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    """Format an aware datetime as the ``YYYY-MM-DDTHH:MM:SSZ`` form GitHub expects."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_next_link(link_header: str | None) -> str | None:
    """Return the ``rel="next"`` URL from a raw ``Link`` header, or ``None`` if absent."""
    if not link_header:
        return None
    for part in link_header.split(","):
        match = _NEXT_LINK_RE.search(part)
        if match:
            return match.group(1)
    return None


def _token_fingerprint(token: str | None) -> str:
    """Short, non-reversible identity used to partition the response cache per token."""
    if not token:
        return "anon"
    return hashlib.sha256(token.encode()).hexdigest()[:12]


def _describe(exc: Exception) -> str:
    """One-line description of a parsing error (no tracebacks, no raw payloads)."""
    if isinstance(exc, KeyError):
        return f"missing field {exc.args[0]!r}"
    if isinstance(exc, ValidationError):
        error = exc.errors()[0]
        loc = ".".join(str(part) for part in error["loc"]) or "value"
        return f"invalid field {loc!r} ({error['msg']})"
    return f"{type(exc).__name__}: {exc}"


@contextmanager
def _unexpected_response(path: str) -> Iterator[None]:
    """Turn data-shape errors while parsing a GitHub payload into :class:`GitHubError`."""
    try:
        yield
    except (KeyError, TypeError, ValueError) as exc:  # ValidationError is a ValueError
        msg = f"Unexpected response from GitHub for {path}: {_describe(exc)}"
        raise GitHubError(msg) from exc


def _progress(
    callback: ProgressCallback | None,
    stage: Stage,
    count: int,
    *,
    done: bool = False,
    total: int | None = None,
) -> None:
    """Send one progress event; a failing callback is logged and never breaks the fetch."""
    if callback is None:
        return
    try:
        callback(ProgressEvent(stage=stage, count=count, done=done, total=total))
    except Exception:
        logger.debug("Progress callback failed for stage %r", stage, exc_info=True)


def _check_sample_size(sample_size: int) -> int:
    if sample_size < 0:
        msg = "sample_size must be >= 0"
        raise ValueError(msg)
    return sample_size


@dataclass(frozen=True, slots=True)
class RateLimitStatus:
    """Rate-limit state reported by GitHub (see :attr:`GitHubClient.rate_limit`)."""

    limit: int | None
    remaining: int
    reset_at: datetime
    resource: str | None


def _parse_rate_limit(response: httpx.Response) -> RateLimitStatus | None:
    """Read the ``X-RateLimit-*`` headers; missing or malformed headers yield ``None``."""
    headers = response.headers
    remaining = headers.get("X-RateLimit-Remaining")
    reset = headers.get("X-RateLimit-Reset")
    if remaining is None or reset is None:
        return None
    limit = headers.get("X-RateLimit-Limit")
    try:
        return RateLimitStatus(
            limit=int(limit) if limit is not None else None,
            remaining=int(remaining),
            reset_at=datetime.fromtimestamp(int(reset), tz=UTC),
            resource=headers.get("X-RateLimit-Resource"),
        )
    except (ValueError, OverflowError, OSError):  # garbage or out-of-range timestamp
        return None


class _Page(NamedTuple):
    data: Any
    link: str | None


class GitHubClient:
    """Async client for the subset of the GitHub REST API RepoPulse needs.

    Use as an async context manager::

        async with GitHubClient(token=token) as client:
            snapshot = await client.fetch_snapshot("fastapi", "fastapi")

    The client does not own ``cache`` (the caller closes it); it creates and closes its own
    :class:`httpx.AsyncClient`. Cache keys are prefixed with a fingerprint of the token so
    different credentials never share cached responses.

    Rate limits: on a 403/429 with ``X-RateLimit-Remaining: 0`` the client waits until
    ``X-RateLimit-Reset``; on a 403/429 with ``Retry-After`` (secondary rate limit) it waits
    that long; a 429, or a 403 whose message mentions a secondary rate limit, without
    either header waits ``DEFAULT_SECONDARY_WAIT_SECONDS``. Each request is retried at most
    ``MAX_RATE_LIMIT_RETRIES`` times, and if a single wait would exceed
    ``max_rate_limit_wait_seconds`` :class:`RateLimited` is raised immediately instead.
    """

    def __init__(
        self,
        token: str | None = None,
        *,
        cache: ResponseCache | None = None,
        cache_ttl_seconds: int = 3600,
        max_concurrency: int = 8,
        base_url: str = DEFAULT_BASE_URL,
        max_rate_limit_wait_seconds: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Clock = _utc_now,
        sleep: Sleep = asyncio.sleep,
        on_rate_limit_wait: RateLimitWaitCallback | None = None,
    ) -> None:
        """Create a client.

        Args:
            token: GitHub token; sent as ``Authorization: Bearer``. Never logged.
            cache: Response cache; defaults to :class:`NullCache` (no caching).
            cache_ttl_seconds: Entries younger than this are served without a request.
            max_concurrency: Maximum number of in-flight HTTP requests.
            base_url: API root, e.g. ``https://api.github.com``.
            max_rate_limit_wait_seconds: Longest single rate-limit wait before giving up.
            transport: Optional httpx transport (e.g. :class:`httpx.MockTransport` in tests).
            clock: Returns the current aware datetime (injectable for tests).
            sleep: Async sleep function (injectable for tests).
            on_rate_limit_wait: Optional hook to show waits to the user (e.g. Rich status).
        """
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": f"repopulse/{__version__}",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers=headers,
            timeout=httpx.Timeout(30.0),
            follow_redirects=True,
            transport=transport,
        )
        self._cache: ResponseCache = cache if cache is not None else NullCache()
        self._cache_identity = _token_fingerprint(token)
        self._cache_ttl_seconds = cache_ttl_seconds
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._max_wait = max_rate_limit_wait_seconds
        self._clock = clock
        self._sleep = sleep
        self._on_rate_limit_wait = on_rate_limit_wait
        self._rate_limit: RateLimitStatus | None = None

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        cache: ResponseCache | None = None,
        **kwargs: Any,
    ) -> Self:
        """Build a client from application settings; ``kwargs`` override constructor args."""
        token = settings.github_token.get_secret_value() if settings.github_token else None
        return cls(
            token=token,
            cache=cache,
            cache_ttl_seconds=settings.cache_ttl_seconds,
            max_concurrency=settings.max_concurrency,
            base_url=settings.github_api_url,
            **kwargs,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._http.aclose()

    @property
    def rate_limit(self) -> RateLimitStatus | None:
        """Latest known rate-limit state (``None`` before any request).

        Concurrent responses can arrive out of order, so within one reset window the lowest
        ``remaining`` seen is kept; a response with a later reset time starts a new window.
        """
        return self._rate_limit

    # ------------------------------------------------------------------ low level

    async def _get(
        self,
        url: str,
        params: dict[str, str | int] | None = None,
        *,
        repo_ref: tuple[str, str] | None = None,
    ) -> _Page:
        """GET one URL through the cache, semaphore and rate-limit handling.

        ``repo_ref`` turns a 404 into :class:`RepoNotFound` for that repository.
        """
        request = self._http.build_request("GET", url, params=params)
        path = request.url.path
        key = f"{self._cache_identity}:{request.url}"
        entry = self._cache.get(key)
        cached_data: Any = None
        if entry is not None:
            try:
                cached_data = json.loads(entry.body)
            except ValueError:
                logger.warning("Ignoring corrupt cache entry for %s", path)
                entry = None
        if entry is not None and entry.is_fresh(self._cache_ttl_seconds, now=self._clock()):
            return _Page(cached_data, entry.link)
        if entry is not None and entry.etag:
            request.headers["If-None-Match"] = entry.etag

        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            response = await self._send(request)
            rate_limit = _parse_rate_limit(response)
            self._update_rate_limit(rate_limit)
            status = response.status_code

            if status == 304 and entry is not None:
                self._cache.put(entry.model_copy(update={"fetched_at": self._clock()}))
                return _Page(cached_data, entry.link)
            if status == 204:
                return _Page([], None)
            if 200 <= status < 300:
                try:
                    data = response.json()
                except ValueError as exc:
                    msg = f"Unexpected response from GitHub for {path}: body is not valid JSON"
                    raise GitHubError(msg, status_code=status) from exc
                self._cache.put(
                    CachedResponse(
                        url=key,
                        etag=response.headers.get("ETag"),
                        body=response.text,
                        link=response.headers.get("Link"),
                        fetched_at=self._clock(),
                    )
                )
                return _Page(data, response.headers.get("Link"))
            if status in (403, 429):
                wait = self._rate_limit_wait(response, rate_limit)
                if wait is not None:
                    reset_at = self._clock() + timedelta(seconds=wait)
                    if wait > self._max_wait or attempt == MAX_RATE_LIMIT_RETRIES:
                        raise RateLimited(reset_at, status_code=status)
                    await self._wait(wait, f"GitHub rate limit hit (HTTP {status})")
                    continue
            self._raise_for_status(response, repo_ref)

        raise AssertionError("unreachable")  # pragma: no cover

    async def _send(self, request: httpx.Request) -> httpx.Response:
        async with self._semaphore:
            try:
                return await self._http.send(request)
            except httpx.HTTPError as exc:
                msg = f"Network error while contacting GitHub ({type(exc).__name__}): {exc}"
                raise GitHubError(msg) from exc

    async def _wait(self, seconds: float, reason: str) -> None:
        logger.warning("%s; waiting %.0f s", reason, seconds)
        if self._on_rate_limit_wait is not None:
            self._on_rate_limit_wait(seconds, reason)
        await self._sleep(seconds)

    def _update_rate_limit(self, new: RateLimitStatus | None) -> None:
        if new is None:
            return
        current = self._rate_limit
        if (
            current is None
            or new.reset_at > current.reset_at
            or (new.reset_at == current.reset_at and new.remaining < current.remaining)
        ):
            self._rate_limit = new

    def _rate_limit_wait(
        self, response: httpx.Response, rate_limit: RateLimitStatus | None
    ) -> float | None:
        """Seconds to wait before retrying a 403/429, or ``None`` if it is not a rate limit.

        ``rate_limit`` is the state parsed from this response's headers.
        """
        retry_after = response.headers.get("Retry-After")
        if retry_after is not None:
            try:
                return max(float(retry_after), 0.0)
            except ValueError:
                return DEFAULT_SECONDARY_WAIT_SECONDS
        if rate_limit is not None and rate_limit.remaining == 0:
            delta = (rate_limit.reset_at - self._clock()).total_seconds()
            return max(delta, 0.0) + 1.0  # 1 s margin for clock skew
        if response.status_code == 429 or "secondary rate limit" in response.text.lower():
            return DEFAULT_SECONDARY_WAIT_SECONDS
        return None

    @staticmethod
    def _raise_for_status(response: httpx.Response, repo_ref: tuple[str, str] | None) -> None:
        status = response.status_code
        if status == 401:
            raise AuthenticationError
        if status == 404 and repo_ref is not None:
            raise RepoNotFound(*repo_ref)
        try:
            detail = str(response.json().get("message", ""))
        except (ValueError, AttributeError):
            detail = ""
        msg = f"GitHub API request failed: HTTP {status} for {response.request.url.path}"
        if detail:
            msg += f" ({detail})"
        raise GitHubError(msg, status_code=status)

    async def iter_pages(
        self,
        path: str,
        params: dict[str, str | int] | None = None,
        *,
        repo_ref: tuple[str, str] | None = None,
    ) -> AsyncGenerator[list[dict[str, Any]]]:
        """Yield each page of a list endpoint, following ``Link: rel="next"``.

        ``per_page=100`` is added to ``params``. The next page is only requested when the
        consumer asks for it, so breaking out of the loop stops pagination (wrap the
        iterator in :func:`contextlib.aclosing` to close it promptly).
        """
        url: str | None = path
        page_params: dict[str, str | int] | None = {**(params or {}), "per_page": PER_PAGE}
        while url is not None:
            page = await self._get(url, page_params, repo_ref=repo_ref)
            if not isinstance(page.data, list):
                msg = f"Unexpected response from GitHub for {path}: expected a JSON list"
                raise GitHubError(msg)
            yield page.data
            url = parse_next_link(page.link)
            page_params = None  # the next link already carries the full query string

    # ------------------------------------------------------------------ endpoints

    async def get_repo(self, owner: str, repo: str) -> Repo:
        """``GET /repos/{owner}/{repo}``; raises :class:`RepoNotFound` on 404."""
        path = f"/repos/{owner}/{repo}"
        page = await self._get(path, repo_ref=(owner, repo))
        with _unexpected_response(path):
            return Repo.from_api(page.data)

    async def list_commits(
        self,
        owner: str,
        repo: str,
        since: datetime,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> list[Commit]:
        """Commits on the default branch since ``since`` (``GET .../commits?since=``).

        An empty repository (HTTP 409) yields an empty list. ``on_progress`` receives
        ``commits`` events (see :mod:`repopulse.progress`).
        """
        commits: list[Commit] = []
        path = f"/repos/{owner}/{repo}/commits"
        pages = self.iter_pages(path, {"since": _iso(since)}, repo_ref=(owner, repo))
        try:
            async with aclosing(pages):
                async for items in pages:
                    with _unexpected_response(path):
                        commits.extend(Commit.from_api(item) for item in items)
                    _progress(on_progress, "commits", len(commits))
        except GitHubError as exc:
            if exc.status_code == 409:  # "Git Repository is empty."
                _progress(on_progress, "commits", 0, done=True)
                return []
            raise
        _progress(on_progress, "commits", len(commits), done=True)
        return commits

    async def list_pull_requests(
        self,
        owner: str,
        repo: str,
        since: datetime,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> list[PullRequest]:
        """Pull requests relevant to the window starting at ``since``.

        The pulls endpoint has no ``since`` parameter, so PRs are listed by
        ``updated_at`` descending and pagination stops at the first PR updated before
        ``since`` (nothing after it can have changed inside the window).

        Of the PRs updated in the window, only those with an event in it are kept:
        ``created_at``, ``closed_at`` or ``merged_at`` >= ``since``. This drops PRs that
        were merely commented on/labelled recently, which do not affect window metrics.
        Consequence: a PR opened before ``since`` that is still open is not returned.
        ``on_progress`` receives ``pull_requests`` events (count = PRs kept so far).
        """
        result: list[PullRequest] = []
        path = f"/repos/{owner}/{repo}/pulls"
        pages = self.iter_pages(
            path,
            {"state": "all", "sort": "updated", "direction": "desc"},
            repo_ref=(owner, repo),
        )
        async with aclosing(pages):
            async for items in pages:
                reached_end = False
                for item in items:
                    with _unexpected_response(path):
                        if datetime.fromisoformat(item["updated_at"]) < since:
                            reached_end = True
                            break
                        pr = PullRequest.from_api(item)
                    events = (pr.created_at, pr.closed_at, pr.merged_at)
                    if any(ts is not None and ts >= since for ts in events):
                        result.append(pr)
                _progress(on_progress, "pull_requests", len(result))
                if reached_end:
                    break
        _progress(on_progress, "pull_requests", len(result), done=True)
        return result

    async def list_issues(
        self,
        owner: str,
        repo: str,
        since: datetime,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> list[Issue]:
        """Issues (pull requests excluded) relevant to the window starting at ``since``.

        Uses ``GET .../issues?state=all&since=`` (GitHub filters on ``updated_at``), then
        keeps issues created or closed at/after ``since``. ``on_progress`` receives
        ``issues`` events (count = issues kept so far).
        """
        result: list[Issue] = []
        path = f"/repos/{owner}/{repo}/issues"
        pages = self.iter_pages(
            path, {"state": "all", "since": _iso(since)}, repo_ref=(owner, repo)
        )
        async with aclosing(pages):
            async for items in pages:
                for item in items:
                    with _unexpected_response(path):
                        if Issue.is_pull_request(item):
                            continue
                        issue = Issue.from_api(item)
                    if issue.created_at >= since or (
                        issue.closed_at is not None and issue.closed_at >= since
                    ):
                        result.append(issue)
                _progress(on_progress, "issues", len(result))
        _progress(on_progress, "issues", len(result), done=True)
        return result

    async def list_contributors(
        self, owner: str, repo: str, *, on_progress: ProgressCallback | None = None
    ) -> list[Contributor]:
        """All-time contributors (``GET .../contributors``, no ``anon``), capped at 500.

        For very large repositories GitHub refuses this list with HTTP 403 ("too large to
        list contributors"); that case returns an empty list with a warning instead of
        failing the whole analysis. ``on_progress`` receives ``contributors`` events.
        """
        result: list[Contributor] = []
        path = f"/repos/{owner}/{repo}/contributors"
        pages = self.iter_pages(path, repo_ref=(owner, repo))
        try:
            async with aclosing(pages):
                async for items in pages:
                    with _unexpected_response(path):
                        result.extend(Contributor.from_api(item) for item in items)
                    _progress(on_progress, "contributors", min(len(result), MAX_CONTRIBUTORS))
                    if len(result) >= MAX_CONTRIBUTORS:
                        break
        except GitHubError as exc:
            if exc.status_code != 403 or isinstance(exc, RateLimited):
                raise
            logger.warning("Contributor list unavailable for %s/%s: %s", owner, repo, exc)
            _progress(on_progress, "contributors", 0, done=True)
            return []
        result = result[:MAX_CONTRIBUTORS]
        _progress(on_progress, "contributors", len(result), done=True)
        return result

    async def list_releases(
        self,
        owner: str,
        repo: str,
        since: datetime,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> list[Release]:
        """Published releases with ``published_at >= since``.

        Drafts (``published_at`` is ``None``; only visible with push access) are excluded.
        The endpoint returns newest first, so no further page is requested after a page
        containing a release published before ``since``. ``on_progress`` receives
        ``releases`` events (count = releases kept so far).
        """
        result: list[Release] = []
        path = f"/repos/{owner}/{repo}/releases"
        pages = self.iter_pages(path, repo_ref=(owner, repo))
        async with aclosing(pages):
            async for items in pages:
                reached_end = False
                for item in items:
                    with _unexpected_response(path):
                        release = Release.from_api(item)
                    if release.draft or release.published_at is None:
                        continue
                    if release.published_at >= since:
                        result.append(release)
                    else:
                        reached_end = True
                _progress(on_progress, "releases", len(result))
                if reached_end:
                    break
        _progress(on_progress, "releases", len(result), done=True)
        return result

    async def _first_response_at(
        self,
        owner: str,
        repo: str,
        path: str,
        author_login: str | None,
        field: Literal["submitted_at", "created_at"],
    ) -> datetime | None:
        """First external response on a reviews/comments list, reading at most
        ``MAX_RESPONSE_PAGES`` pages (see :mod:`repopulse.github.responses`)."""
        pages = self.iter_pages(path, repo_ref=(owner, repo))
        async with aclosing(pages):
            read = 0
            async for items in pages:
                with _unexpected_response(path):
                    found = first_external_at(items, author_login, field)
                read += 1
                if found is not None:
                    return found
                if read >= MAX_RESPONSE_PAGES:
                    logger.debug(
                        "No external response in first %d pages of %s; treating as none",
                        MAX_RESPONSE_PAGES,
                        path,
                    )
                    return None
        return None

    async def fetch_pr_responses(
        self,
        owner: str,
        repo: str,
        prs: Iterable[PullRequest],
        *,
        since: datetime,
        sample_size: int,
        on_progress: ProgressCallback | None = None,
    ) -> tuple[PullRequestResponse, ...]:
        """First-review times for the ``sample_size`` most recently created eligible PRs.

        Eligible (same definition as :func:`repopulse.metrics.pulls.pr_review_wait`): not a
        draft, author not a bot (a ``None`` author is kept) and ``created_at >= since``.
        Filtering happens before sampling so no requests are spent on PRs the metric drops.

        One ``GET .../pulls/{n}/reviews`` per sampled PR, run concurrently (bounded by the
        client semaphore). A review counts if its author is neither the PR author nor a bot
        and it has been submitted (pending reviews are ignored). A PR that returns 404
        (e.g. deleted) is left out of the result; other errors propagate.
        Result order: newest PR first. ``on_progress`` receives ``reviews`` events
        (``total`` = sample size, one step per finished PR).
        """
        processed = 0

        async def one(pr: PullRequest) -> PullRequestResponse | None:
            nonlocal processed
            result = await fetch(pr)
            processed += 1
            _progress(on_progress, "reviews", processed, total=len(sample))
            return result

        async def fetch(pr: PullRequest) -> PullRequestResponse | None:
            path = f"/repos/{owner}/{repo}/pulls/{pr.number}/reviews"
            author = pr.author.login if pr.author else None
            try:
                at = await self._first_response_at(owner, repo, path, author, "submitted_at")
            except RepoNotFound:
                logger.info("Skipping PR #%d of %s/%s: not found", pr.number, owner, repo)
                return None
            return PullRequestResponse(number=pr.number, first_review_at=at)

        eligible = (
            pr for pr in prs if not pr.draft and not _is_bot(pr.author) and pr.created_at >= since
        )
        sample = most_recent(eligible, _check_sample_size(sample_size))
        results = await asyncio.gather(*(one(pr) for pr in sample))
        _progress(on_progress, "reviews", len(sample), done=True, total=len(sample))
        return tuple(r for r in results if r is not None)

    async def fetch_issue_responses(
        self,
        owner: str,
        repo: str,
        issues: Iterable[Issue],
        *,
        since: datetime,
        sample_size: int,
        on_progress: ProgressCallback | None = None,
    ) -> tuple[IssueResponse, ...]:
        """First-response times for the ``sample_size`` most recently created eligible issues.

        Eligible (same definition as :func:`repopulse.metrics.issues.issue_first_response`):
        author not a bot (a ``None`` author is kept) and ``created_at >= since``. Filtering
        happens before sampling so no requests are spent on issues the metric drops.

        One ``GET .../issues/{n}/comments`` per sampled issue that has comments (an issue
        whose ``comments`` count is 0 gets ``None`` without a request). A comment counts if
        its author is neither the issue author nor a bot. Issues returning 404 are left out
        of the result; other errors propagate. Result order: newest issue first.
        ``on_progress`` receives ``comments`` events (``total`` = sample size, one step per
        finished issue).
        """
        processed = 0

        async def one(issue: Issue) -> IssueResponse | None:
            nonlocal processed
            result = await fetch(issue)
            processed += 1
            _progress(on_progress, "comments", processed, total=len(sample))
            return result

        async def fetch(issue: Issue) -> IssueResponse | None:
            if issue.comments == 0:
                return IssueResponse(number=issue.number, first_response_at=None)
            path = f"/repos/{owner}/{repo}/issues/{issue.number}/comments"
            author = issue.author.login if issue.author else None
            try:
                at = await self._first_response_at(owner, repo, path, author, "created_at")
            except RepoNotFound:
                logger.info("Skipping issue #%d of %s/%s: not found", issue.number, owner, repo)
                return None
            return IssueResponse(number=issue.number, first_response_at=at)

        eligible = (i for i in issues if not _is_bot(i.author) and i.created_at >= since)
        sample = most_recent(eligible, _check_sample_size(sample_size))
        results = await asyncio.gather(*(one(issue) for issue in sample))
        _progress(on_progress, "comments", len(sample), done=True, total=len(sample))
        return tuple(r for r in results if r is not None)

    async def fetch_snapshot(
        self,
        owner: str,
        repo: str,
        since: datetime | None = None,
        *,
        since_days: int = 90,
        response_sample_size: int = 100,
        on_progress: ProgressCallback | None = None,
    ) -> RepoSnapshot:
        """Fetch everything needed for one analysis run.

        ``since`` must be timezone-aware. When omitted it defaults to ``since_days`` before
        now, truncated to midnight UTC so repeated runs on the same day reuse cached
        responses (the query string is part of the cache key).

        The repository is fetched first so a missing repo fails fast with
        :class:`RepoNotFound`; the collections are then fetched concurrently. Finally the
        review/first-response data for the ``response_sample_size`` most recent PRs and
        issues is fetched concurrently (``0`` disables it: no extra requests).

        ``on_progress`` receives :class:`~repopulse.progress.ProgressEvent` updates for every
        stage (each stage finishes with exactly one ``done=True`` event, see
        :mod:`repopulse.progress`). Exceptions raised by the callback are logged at debug
        level and ignored. A missing repository fails before any event is sent.
        """
        now = self._clock()
        if since is None:
            since = (now.astimezone(UTC) - timedelta(days=since_days)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
        elif since.tzinfo is None:
            msg = "since must be a timezone-aware datetime"
            raise ValueError(msg)
        since = since.astimezone(UTC)
        _check_sample_size(response_sample_size)

        repo_info = await self.get_repo(owner, repo)
        _progress(on_progress, "repo", 1, done=True, total=1)
        commits, pulls, issues, contributors, releases = await asyncio.gather(
            self.list_commits(owner, repo, since, on_progress=on_progress),
            self.list_pull_requests(owner, repo, since, on_progress=on_progress),
            self.list_issues(owner, repo, since, on_progress=on_progress),
            self.list_contributors(owner, repo, on_progress=on_progress),
            self.list_releases(owner, repo, since, on_progress=on_progress),
        )
        pr_responses, issue_responses = await asyncio.gather(
            self.fetch_pr_responses(
                owner,
                repo,
                pulls,
                since=since,
                sample_size=response_sample_size,
                on_progress=on_progress,
            ),
            self.fetch_issue_responses(
                owner,
                repo,
                issues,
                since=since,
                sample_size=response_sample_size,
                on_progress=on_progress,
            ),
        )
        return RepoSnapshot(
            repo=repo_info,
            since=since,
            fetched_at=now,
            commits=tuple(commits),
            pull_requests=tuple(pulls),
            issues=tuple(issues),
            contributors=tuple(contributors),
            releases=tuple(releases),
            pr_responses=pr_responses,
            issue_responses=issue_responses,
            response_sample_size=response_sample_size,
        )
