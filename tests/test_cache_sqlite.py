"""Tests for the SQLite response cache and the cache factory."""

import logging
import os
import sqlite3
import stat
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from repopulse.cache import (
    CachedResponse,
    NullCache,
    ResponseCache,
    SqliteCache,
    factory,
    open_cache,
)
from repopulse.cache.sqlite import MEMORY, SCHEMA_VERSION
from repopulse.config import Settings

URL = "https://api.github.com/repos/octo/hello/commits?per_page=100"
NOW = datetime(2024, 5, 1, 12, 30, 15, 123456, tzinfo=UTC)


def _entry(url: str = URL, **update: object) -> CachedResponse:
    entry = CachedResponse(
        url=url,
        etag='W/"abc"',
        body='[{"sha": "1"}]',
        link='<https://api.github.com/x?page=2>; rel="next"',
        fetched_at=NOW,
    )
    return entry.model_copy(update=update)


def test_satisfies_protocol() -> None:
    cache: ResponseCache = SqliteCache(MEMORY)
    cache.close()


def test_get_missing_returns_none() -> None:
    with SqliteCache(MEMORY) as cache:
        assert cache.get(URL) is None


def test_put_get_roundtrip_preserves_utc() -> None:
    with SqliteCache(MEMORY) as cache:
        cache.put(_entry())
        got = cache.get(URL)

    assert got == _entry()
    assert got is not None
    assert got.fetched_at.utcoffset() == timedelta(0)


def test_roundtrip_with_null_fields() -> None:
    entry = _entry(etag=None, link=None)
    with SqliteCache(MEMORY) as cache:
        cache.put(entry)
        assert cache.get(URL) == entry


def test_non_utc_input_is_stored_as_same_instant() -> None:
    plus3 = timezone(timedelta(hours=3))
    entry = CachedResponse(
        url=URL, etag=None, body="{}", link=None, fetched_at=NOW.astimezone(plus3)
    )
    with SqliteCache(MEMORY) as cache:
        cache.put(entry)
        got = cache.get(URL)

    assert got is not None
    assert got.fetched_at == NOW
    assert got.fetched_at.tzinfo == UTC


def test_put_replaces_existing_url() -> None:
    later = NOW + timedelta(hours=2)
    with SqliteCache(MEMORY) as cache:
        cache.put(_entry())
        cache.put(_entry(etag='"new"', body="[]", link=None, fetched_at=later))
        got = cache.get(URL)
        count = cache._conn.execute("SELECT COUNT(*) FROM responses").fetchone()[0]

    assert got == _entry(etag='"new"', body="[]", link=None, fetched_at=later)
    assert count == 1


def test_urls_are_distinct_keys() -> None:
    other = URL + "&page=2"
    with SqliteCache(MEMORY) as cache:
        cache.put(_entry())
        cache.put(_entry(url=other, body="[2]"))
        first, second = cache.get(URL), cache.get(other)

    assert first is not None and first.body == '[{"sha": "1"}]'
    assert second is not None and second.body == "[2]"


def test_clear_removes_all_entries() -> None:
    with SqliteCache(MEMORY) as cache:
        cache.put(_entry())
        cache.put(_entry(url=URL + "&page=2"))
        cache.clear()
        assert cache.get(URL) is None
        assert cache.get(URL + "&page=2") is None


def test_close_is_idempotent() -> None:
    cache = SqliteCache(MEMORY)
    cache.close()
    cache.close()
    with cache:
        pass  # __exit__ closes again


def test_persists_across_reopen(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite3"
    with SqliteCache(path) as cache:
        cache.put(_entry())

    with SqliteCache(path) as cache:
        assert cache.get(URL) == _entry()


def test_uses_wal_journal_mode(tmp_path: Path) -> None:
    with SqliteCache(tmp_path / "c.sqlite3") as cache:
        (mode,) = cache._conn.execute("PRAGMA journal_mode").fetchone()
    assert mode == "wal"


def test_creates_missing_parent_directories(tmp_path: Path) -> None:
    path = tmp_path / "a" / "b" / "cache.sqlite3"
    with SqliteCache(path) as cache:
        cache.put(_entry())
    assert path.is_file()


def test_schema_version_mismatch_resets_cache(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite3"
    with SqliteCache(path) as cache:
        cache.put(_entry())
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.close()

    with SqliteCache(path) as cache:
        assert cache.get(URL) is None
        (version,) = cache._conn.execute("PRAGMA user_version").fetchone()
        cache.put(_entry())
        assert cache.get(URL) == _entry()
    assert version == SCHEMA_VERSION


def test_corrupt_file_is_recreated(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite3"
    path.write_bytes(b"this is not a sqlite database" * 100)

    with SqliteCache(path) as cache:
        assert cache.get(URL) is None
        cache.put(_entry())
        assert cache.get(URL) == _entry()


def test_open_cache_disabled_returns_null_cache(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "cache.sqlite3"
    cache = open_cache(Settings(cache_path=path), enabled=False)

    assert isinstance(cache, NullCache)
    assert not path.parent.exists()


def test_open_cache_enabled_uses_settings_path(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "cache.sqlite3"
    cache = open_cache(Settings(cache_path=path))
    try:
        assert isinstance(cache, SqliteCache)
        assert cache.path == path
        assert path.is_file()
    finally:
        cache.close()


def test_open_cache_falls_back_to_null_cache_on_os_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")

    with caplog.at_level(logging.WARNING):
        cache = open_cache(Settings(cache_path=blocker / "cache.sqlite3"))

    assert isinstance(cache, NullCache)
    assert "continuing without it" in caplog.text


def test_open_cache_falls_back_to_null_cache_on_sqlite_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(path: Path) -> SqliteCache:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(factory, "SqliteCache", broken)

    with caplog.at_level(logging.WARNING):
        cache = open_cache(Settings(cache_path=tmp_path / "cache.sqlite3"))

    assert isinstance(cache, NullCache)
    assert "database is locked" in caplog.text


class _FailingConnection:
    """Stands in for a connection whose every statement fails (disk full, locked, ...)."""

    def execute(self, *args: object) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    def close(self) -> None:
        return None


def test_runtime_sqlite_errors_are_swallowed_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cache = SqliteCache(MEMORY)
    cache._conn.close()
    cache._conn = _FailingConnection()  # type: ignore[assignment]

    with caplog.at_level(logging.WARNING):
        assert cache.get(URL) is None
        cache.put(_entry())
        cache.clear()
    cache.close()

    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 3
    assert all("disk I/O error" in m for m in messages)


def test_write_to_read_only_database_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite3"
    with SqliteCache(path) as cache:
        cache.put(_entry())
        cache._conn.execute("PRAGMA query_only = ON")  # same error path as a read-only file
        cache.put(_entry(url=URL + "&page=2"))
        cache.clear()
        assert cache.get(URL) == _entry()
        assert cache.get(URL + "&page=2") is None


def test_closed_cache_still_raises() -> None:
    cache = SqliteCache(MEMORY)
    cache.close()

    with pytest.raises(sqlite3.ProgrammingError):
        cache.get(URL)
    with pytest.raises(sqlite3.ProgrammingError):
        cache.put(_entry())
    with pytest.raises(sqlite3.ProgrammingError):
        cache.clear()


def test_sets_busy_timeout(tmp_path: Path) -> None:
    with SqliteCache(tmp_path / "c.sqlite3") as cache:
        (timeout_ms,) = cache._conn.execute("PRAGMA busy_timeout").fetchone()
    assert timeout_ms == 5000


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@posix_only
def test_new_cache_dir_and_file_are_private(tmp_path: Path) -> None:
    path = tmp_path / "a" / "repopulse" / "cache.sqlite3"
    with SqliteCache(path) as cache:
        cache.put(_entry())

    assert _mode(path.parent) == 0o700
    assert _mode(path) == 0o600
    wal = Path(f"{path}-wal")
    assert not wal.exists() or _mode(wal) == 0o600


@posix_only
def test_existing_file_is_made_private_but_existing_dir_is_untouched(tmp_path: Path) -> None:
    path = tmp_path / "cache.sqlite3"
    tmp_path.chmod(0o755)
    path.touch(mode=0o644)
    path.chmod(0o644)

    with SqliteCache(path):
        pass

    assert _mode(path) == 0o600
    assert _mode(tmp_path) == 0o755


def test_chmod_failure_is_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(path: object, mode: int) -> None:
        raise PermissionError("not allowed")

    monkeypatch.setattr(os, "chmod", deny)
    path = tmp_path / "sub" / "cache.sqlite3"

    with SqliteCache(path) as cache:
        cache.put(_entry())
        assert cache.get(URL) == _entry()
    assert os.path.isfile(path)
