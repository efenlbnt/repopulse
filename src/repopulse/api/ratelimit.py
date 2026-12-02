"""Small in-memory, per-client rate limiter for the HTTP API (sliding window log)."""

import time
from collections import deque
from collections.abc import Callable


class RateLimiter:
    """Allow at most ``limit`` hits per ``window_seconds`` for each key (e.g. a client IP).

    Each key keeps at most ``limit`` timestamps, and keys without a hit in the last window
    are dropped (checked at most once per window), so memory stays bounded by the number
    of recently active clients.
    """

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._last_sweep = clock()

    def hit(self, key: str) -> float | None:
        """Record a hit for ``key``.

        Returns ``None`` when it is allowed, otherwise the seconds until the next hit
        would be allowed (a rejected hit is not recorded).
        """
        now = self._clock()
        retry = self._retry_after(key, now)
        if retry is None:
            self._hits.setdefault(key, deque()).append(now)
        return retry

    def check(self, key: str) -> float | None:
        """Return what :meth:`hit` would return, without recording a hit."""
        return self._retry_after(key, self._clock())

    def _retry_after(self, key: str, now: float) -> float | None:
        self._sweep(now)
        hits = self._hits.get(key)
        if hits is None:
            return None
        while hits and now - hits[0] >= self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            return self._window - (now - hits[0])
        return None

    def _sweep(self, now: float) -> None:
        if now - self._last_sweep < self._window:
            return
        self._last_sweep = now
        self._hits = {
            key: hits for key, hits in self._hits.items() if hits and now - hits[-1] < self._window
        }
