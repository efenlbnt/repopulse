"""HTTP response cache contract shared by the GitHub client and cache backends.

Contract
--------
The cache is a dumb key-value store. The key is chosen by the GitHub client and stored in
:attr:`CachedResponse.url`: ``"{identity}:{full request URL}"`` (query string included),
where ``identity`` is a short SHA-256 fingerprint of the access token or ``"anon"``. The
identity prefix keeps responses fetched with one token from being served to another
token (or to unauthenticated runs); the token itself is never stored. The cache never
decides freshness; the GitHub client does:

1. ``entry = cache.get(key)``.
2. If ``entry`` is fresh (``entry.is_fresh(ttl_seconds)``), use ``entry.body`` and
   ``entry.link`` without any network request.
3. Otherwise send the request; if ``entry`` exists and has an ``etag``, add
   ``If-None-Match: <etag>``.
4. On ``304 Not Modified``: reuse ``entry.body`` / ``entry.link`` and call
   ``cache.put(entry.model_copy(update={"fetched_at": now}))`` to restart the TTL.
5. On ``200 OK``: ``cache.put(CachedResponse(...))`` with the new body, ``ETag`` and
   ``Link`` headers.
6. Error responses are never cached.

``put`` replaces any existing entry for the same key. Backends must be safe to use from a
single asyncio event loop (calls are synchronous and short); ``close`` releases resources
and is idempotent.
"""

from datetime import UTC, datetime, timedelta
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from repopulse.models import UtcDatetime


class CachedResponse(BaseModel):
    """A cached successful GitHub API response."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    url: str
    """Cache key: ``"{identity}:{request URL}"`` (see the module docstring)."""
    etag: str | None
    body: str
    """Raw JSON response text, exactly as received."""
    link: str | None
    """Raw ``Link`` response header (pagination); ``None`` when absent."""
    fetched_at: UtcDatetime
    """When the response was last fetched or revalidated (304)."""

    def is_fresh(self, ttl_seconds: int, *, now: datetime | None = None) -> bool:
        """Return True if the entry is younger than ``ttl_seconds``."""
        current = now if now is not None else datetime.now(UTC)
        return current - self.fetched_at < timedelta(seconds=ttl_seconds)


class ResponseCache(Protocol):
    """Storage backend for :class:`CachedResponse` entries, keyed by :attr:`~CachedResponse.url`."""

    def get(self, url: str) -> CachedResponse | None: ...  # pragma: no cover

    def put(self, entry: CachedResponse) -> None: ...  # pragma: no cover

    def clear(self) -> None: ...  # pragma: no cover

    def close(self) -> None: ...  # pragma: no cover


class NullCache:
    """A cache that stores nothing (used for ``--no-cache``)."""

    def get(self, url: str) -> CachedResponse | None:
        return None

    def put(self, entry: CachedResponse) -> None:
        return None

    def clear(self) -> None:
        return None

    def close(self) -> None:
        return None
