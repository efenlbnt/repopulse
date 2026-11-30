"""Tests for the cache contract and NullCache."""

from datetime import UTC, datetime, timedelta

from repopulse.cache import CachedResponse, NullCache, ResponseCache

NOW = datetime(2024, 5, 1, 12, tzinfo=UTC)


def _entry(fetched_at: datetime = NOW) -> CachedResponse:
    return CachedResponse(
        url="https://api.github.com/repos/octo/hello",
        etag='W/"abc"',
        body='{"full_name": "octo/hello"}',
        link=None,
        fetched_at=fetched_at,
    )


def test_entry_is_fresh_within_ttl() -> None:
    entry = _entry()

    assert entry.is_fresh(3600, now=NOW + timedelta(minutes=59)) is True
    assert entry.is_fresh(3600, now=NOW + timedelta(hours=1)) is False
    assert entry.is_fresh(0, now=NOW) is False


def test_is_fresh_defaults_to_current_time() -> None:
    assert _entry(datetime.now(UTC)).is_fresh(3600) is True
    assert _entry(NOW).is_fresh(3600) is False


def test_null_cache_stores_nothing() -> None:
    cache: ResponseCache = NullCache()

    cache.put(_entry())

    assert cache.get(_entry().url) is None
    cache.clear()
    cache.close()
    cache.close()
