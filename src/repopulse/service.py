"""Application services shared by the CLI and (later) the FastAPI app.

This layer wires settings, the response cache and the GitHub client together so the
front ends stay thin and contain no async orchestration of their own.
"""

import asyncio
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from repopulse import __version__
from repopulse.cache import open_cache
from repopulse.config import Settings
from repopulse.github import GitHubClient, RateLimitStatus
from repopulse.github.client import RateLimitWaitCallback
from repopulse.models import RepoSnapshot
from repopulse.progress import ProgressCallback
from repopulse.report import AnalysisReport, build_report


@dataclass(frozen=True, slots=True)
class FetchResult:
    """Outcome of :func:`fetch_repository`.

    ``rate_limit`` is the state reported by the last network response; it is ``None`` when
    every response came from the cache. ``sampling_disabled_reason`` explains why review /
    first-response sampling was turned off automatically (``None`` when it was not); the
    effective sample size is ``snapshot.response_sample_size``.
    """

    snapshot: RepoSnapshot
    rate_limit: RateLimitStatus | None
    sampling_disabled_reason: str | None = None


async def fetch_repository(
    owner: str,
    repo: str,
    *,
    settings: Settings,
    use_cache: bool = True,
    since: datetime | None = None,
    since_days: int | None = None,
    response_sample_size: int | None = None,
    on_rate_limit_wait: RateLimitWaitCallback | None = None,
    on_progress: ProgressCallback | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FetchResult:
    """Fetch a :class:`RepoSnapshot` for ``owner/repo``.

    The window starts at ``since`` (timezone-aware) when given; otherwise ``since_days``
    (default ``settings.default_since_days``) days before now, truncated to midnight UTC.

    Opens the response cache (a no-op cache when ``use_cache`` is false) and always closes
    it again. GitHub failures propagate as :class:`repopulse.github.GitHubError` subclasses.
    ``clock`` overrides the client's notion of "now" (for deterministic tests); when ``None``
    the client's default UTC clock is used. ``on_progress`` is forwarded to the client.

    ``response_sample_size`` defaults to ``settings.response_sample_size``. Without a GitHub
    token that default drops to ``0`` (the sample alone would exceed the 60 requests/hour
    unauthenticated limit); an explicitly passed value is always honoured.
    """
    days = since_days if since_days is not None else settings.default_since_days
    sampling_disabled_reason: str | None = None
    sample_size = response_sample_size
    if sample_size is None:
        sample_size = settings.response_sample_size
        if settings.github_token is None and sample_size > 0:
            sample_size = 0
            sampling_disabled_reason = "GITHUB_TOKEN is not set"
    client_kwargs: dict[str, Any] = {} if clock is None else {"clock": clock}
    cache = open_cache(settings, enabled=use_cache)
    try:
        async with GitHubClient.from_settings(
            settings, cache=cache, on_rate_limit_wait=on_rate_limit_wait, **client_kwargs
        ) as client:
            snapshot = await client.fetch_snapshot(
                owner,
                repo,
                since,
                since_days=days,
                response_sample_size=sample_size,
                on_progress=on_progress,
            )
            return FetchResult(
                snapshot=snapshot,
                rate_limit=client.rate_limit,
                sampling_disabled_reason=sampling_disabled_reason,
            )
    finally:
        cache.close()


async def analyze_repository(
    owner: str,
    repo: str,
    *,
    settings: Settings,
    use_cache: bool = True,
    since: datetime | None = None,
    since_days: int | None = None,
    response_sample_size: int | None = None,
    on_rate_limit_wait: RateLimitWaitCallback | None = None,
    on_progress: ProgressCallback | None = None,
    clock: Callable[[], datetime] | None = None,
    no_ai: bool = False,
    on_ai_start: Callable[[], None] | None = None,
    on_ai_error: Callable[[str], None] | None = None,
) -> AnalysisReport:
    """Fetch ``owner/repo`` and build its :class:`AnalysisReport`.

    Parameters are those of :func:`fetch_repository`. Health weights come from
    ``settings.health_weights``; ``generated_at`` is ``clock()`` (or now, UTC) and
    ``elapsed_seconds`` is the wall time of the fetch.

    When an Anthropic API key is configured and ``no_ai`` is false, an AI summary is added
    as ``ai_summary``: ``on_ai_start()`` is called right before the request, and if it
    fails the report is returned without a summary and ``on_ai_error(reason)`` gets the
    user-facing reason. Without a key the summary is skipped silently.
    """
    started = time.perf_counter()
    result = await fetch_repository(
        owner,
        repo,
        settings=settings,
        use_cache=use_cache,
        since=since,
        since_days=since_days,
        response_sample_size=response_sample_size,
        on_rate_limit_wait=on_rate_limit_wait,
        on_progress=on_progress,
        clock=clock,
    )
    elapsed = time.perf_counter() - started
    limit = result.rate_limit
    report = build_report(
        result.snapshot,
        tool_version=__version__,
        generated_at=clock() if clock is not None else datetime.now(UTC),
        cache_enabled=use_cache,
        weights=settings.health_weights,
        elapsed_seconds=elapsed,
        sampling_disabled_reason=result.sampling_disabled_reason,
        rate_limit_remaining=limit.remaining if limit is not None else None,
        rate_limit_limit=limit.limit if limit is not None else None,
    )
    if no_ai or not settings.ai_enabled:
        return report
    # Imported lazily: the Anthropic SDK adds about a second to every CLI start-up.
    from repopulse.ai.summarizer import AISummaryError, summarize

    if on_ai_start is not None:
        on_ai_start()
    try:
        summary = await summarize(report, settings)
    except AISummaryError as exc:
        if on_ai_error is not None:
            on_ai_error(str(exc))
        return report
    return report.model_copy(update={"ai_summary": summary})


async def analyze_repositories(
    repos: Sequence[tuple[str, str]],
    *,
    settings: Settings,
    use_cache: bool = True,
    since: datetime | None = None,
    since_days: int | None = None,
    response_sample_size: int | None = None,
    on_rate_limit_wait: RateLimitWaitCallback | None = None,
    clock: Callable[[], datetime] | None = None,
) -> list[AnalysisReport]:
    """Analyze several ``(owner, repo)`` pairs concurrently; reports keep the input order.

    Each analysis opens its own cache connection (SQLite WAL + busy timeout make that
    safe). The first GitHub failure propagates. No AI summaries are written.
    """
    return list(
        await asyncio.gather(
            *(
                analyze_repository(
                    owner,
                    repo,
                    settings=settings,
                    use_cache=use_cache,
                    since=since,
                    since_days=since_days,
                    response_sample_size=response_sample_size,
                    on_rate_limit_wait=on_rate_limit_wait,
                    clock=clock,
                    no_ai=True,
                )
                for owner, repo in repos
            )
        )
    )
