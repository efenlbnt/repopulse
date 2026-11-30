"""Choose a cache backend from settings (used by the CLI and API)."""

import logging
import sqlite3

from repopulse.cache.base import NullCache, ResponseCache
from repopulse.cache.sqlite import SqliteCache
from repopulse.config import Settings

logger = logging.getLogger(__name__)


def open_cache(settings: Settings, *, enabled: bool = True) -> ResponseCache:
    """Return a :class:`SqliteCache` at ``settings.cache_path``, or a no-op cache.

    ``enabled=False`` (``--no-cache``) returns :class:`NullCache`; no file is touched.
    If the cache cannot be opened (unwritable directory, locked or unreadable file, ...)
    a warning is logged and :class:`NullCache` is returned: the cache never stops the tool.
    """
    if not enabled:
        return NullCache()
    try:
        return SqliteCache(settings.cache_path)
    except (OSError, sqlite3.Error) as exc:
        logger.warning(
            "Response cache at %s is unavailable (%s: %s); continuing without it",
            settings.cache_path,
            type(exc).__name__,
            exc,
        )
        return NullCache()
