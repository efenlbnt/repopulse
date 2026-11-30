"""SQLite-backed :class:`~repopulse.cache.base.ResponseCache`.

Storage
-------
A single ``responses`` table keyed by URL. ``fetched_at`` is stored as ISO-8601 UTC text
and converted back to an aware UTC datetime on read. The schema version lives in
``PRAGMA user_version``; when it does not match :data:`SCHEMA_VERSION` the table is
dropped and recreated (it is only a cache, so losing entries is harmless).

Corrupt files
-------------
If the database file exists but cannot be read as SQLite (``sqlite3.DatabaseError``
while opening), the file and its ``-wal`` / ``-shm`` side files are deleted and a fresh
database is created. A cache must never stop the tool from running.

Runtime errors
--------------
``sqlite3`` errors raised by :meth:`SqliteCache.get` / ``put`` / ``clear`` (read-only
file, disk full, database locked by another process, ...) are logged and swallowed:
``get`` returns ``None`` and ``put`` / ``clear`` do nothing. Calling a closed cache is a
programming error and still raises :class:`sqlite3.ProgrammingError`.

Privacy
-------
Cached bodies can contain private-repository data, so a newly created cache directory gets
mode ``0o700`` and the database file always gets ``0o600`` (best effort: ``chmod``
failures, e.g. on Windows, are ignored).
"""

import logging
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

from repopulse.cache.base import CachedResponse

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
"""Bump when the table layout changes; existing caches are then rebuilt."""

MEMORY = Path(":memory:")
"""Pass as ``path`` for an in-memory cache (useful in tests)."""

BUSY_TIMEOUT_SECONDS = 5.0
"""How long to wait for a lock held by another process (e.g. two CLI runs) before failing."""

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS responses (
    url        TEXT PRIMARY KEY,
    etag       TEXT,
    body       TEXT NOT NULL,
    link       TEXT,
    fetched_at TEXT NOT NULL
)
"""

_UPSERT = """
INSERT INTO responses (url, etag, body, link, fetched_at)
VALUES (?, ?, ?, ?, ?)
ON CONFLICT(url) DO UPDATE SET
    etag = excluded.etag,
    body = excluded.body,
    link = excluded.link,
    fetched_at = excluded.fetched_at
"""


class SqliteCache:
    """Persistent response cache stored in a single SQLite file.

    Calls are synchronous and meant to be made from one thread (the asyncio event loop).
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._closed = False
        if path != MEMORY and not path.parent.exists():
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _chmod(path.parent, 0o700)
        try:
            self._conn = self._open()
        except sqlite3.DatabaseError:
            # Only reachable for on-disk files: an in-memory database cannot be corrupt.
            for suffix in ("", "-wal", "-shm"):
                Path(f"{path}{suffix}").unlink(missing_ok=True)
            self._conn = self._open()

    def _open(self) -> sqlite3.Connection:
        if self.path != MEMORY:
            # Create the file ourselves so it is never world-readable, even briefly.
            self.path.touch(mode=0o600, exist_ok=True)
            _chmod(self.path, 0o600)
        # autocommit; ``timeout`` sets SQLite's busy timeout.
        conn = sqlite3.connect(self.path, isolation_level=None, timeout=BUSY_TIMEOUT_SECONDS)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            (version,) = conn.execute("PRAGMA user_version").fetchone()
            if version != SCHEMA_VERSION:
                conn.execute("DROP TABLE IF EXISTS responses")
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.execute(_CREATE_TABLE)
        except sqlite3.DatabaseError:
            conn.close()
            raise
        return conn

    def get(self, url: str) -> CachedResponse | None:
        try:
            row = self._conn.execute(
                "SELECT url, etag, body, link, fetched_at FROM responses WHERE url = ?",
                (url,),
            ).fetchone()
        except sqlite3.ProgrammingError:
            raise
        except sqlite3.Error as exc:
            _log_error("read", exc)
            return None
        if row is None:
            return None
        url_, etag, body, link, fetched_at = row
        return CachedResponse(
            url=url_,
            etag=etag,
            body=body,
            link=link,
            fetched_at=datetime.fromisoformat(fetched_at),
        )

    def put(self, entry: CachedResponse) -> None:
        values = (
            entry.url,
            entry.etag,
            entry.body,
            entry.link,
            entry.fetched_at.astimezone(UTC).isoformat(),
        )
        try:
            self._conn.execute(_UPSERT, values)
        except sqlite3.ProgrammingError:
            raise
        except sqlite3.Error as exc:
            _log_error("write", exc)

    def clear(self) -> None:
        try:
            self._conn.execute("DELETE FROM responses")
        except sqlite3.ProgrammingError:
            raise
        except sqlite3.Error as exc:
            _log_error("clear", exc)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def _chmod(path: Path, mode: int) -> None:
    """Best-effort ``chmod`` (may fail on Windows or foreign-owned files)."""
    try:
        os.chmod(path, mode)
    except OSError as exc:
        logger.debug("Could not chmod %s: %s", path, exc)


def _log_error(action: str, exc: sqlite3.Error) -> None:
    logger.warning(
        "Response cache %s failed (%s: %s); continuing without it", action, type(exc).__name__, exc
    )
