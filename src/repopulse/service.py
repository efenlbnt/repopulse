"""Application services shared by the CLI and (later) the FastAPI app.

This layer wires settings, the response cache and the GitHub client together so the
front ends stay thin and contain no async orchestration of their own.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from repopulse.cache import open_cache
from repopulse.config import Settings
from repopulse.github import GitHubClient, RateLimitStatus
from repopulse.github.client import RateLimitWaitCallback
from repopulse.models import RepoSnapshot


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
    since_days: int,
    response_sample_size: int | None = None,
    on_rate_limit_wait: RateLimitWaitCallback | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FetchResult:
    """Fetch a :class:`RepoSnapshot` for ``owner/repo`` covering the last ``since_days`` days.

    Opens the response cache (a no-op cache when ``use_cache`` is false) and always closes
    it again. GitHub failures propagate as :class:`repopulse.github.GitHubError` subclasses.
    ``clock`` overrides the client's notion of "now" (for deterministic tests); when ``None``
    the client's default UTC clock is used.

    ``response_sample_size`` defaults to ``settings.response_sample_size``. Without a GitHub
    token that default drops to ``0`` (the sample alone would exceed the 60 requests/hour
    unauthenticated limit); an explicitly passed value is always honoured.
    """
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
                owner, repo, since_days=since_days, response_sample_size=sample_size
            )
            return FetchResult(
                snapshot=snapshot,
                rate_limit=client.rate_limit,
                sampling_disabled_reason=sampling_disabled_reason,
            )
    finally:
        cache.close()
