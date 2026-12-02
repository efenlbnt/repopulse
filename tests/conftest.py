"""Shared pytest fixtures for RepoPulse."""

import asyncio
import os
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path

import pytest

# Typer and Rich decide at import / console-creation time whether to emit ANSI colors, and
# they force them on when GITHUB_ACTIONS / FORCE_COLOR / PY_COLORS is set. Disable that
# before the CLI is imported so CLI test output is plain text locally, in CI and in
# developer shells that force colors.
os.environ["_TYPER_FORCE_DISABLE_TERMINAL"] = "1"
for _name in ("FORCE_COLOR", "PY_COLORS", "CLICOLOR_FORCE", "TTY_COMPATIBLE"):
    os.environ.pop(_name, None)

from repopulse.config import get_settings  # noqa: E402 - must follow the env setup above

_ISOLATED_ENV_VARS = ("GITHUB_TOKEN", "ANTHROPIC_API_KEY")


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Isolate every test from the developer's environment and ``.env`` file.

    - Removes secrets and all ``REPOPULSE_*`` variables from the environment.
    - Changes into an empty temporary directory so a local ``.env`` is never read.
    - Clears the cached settings before and after the test.
    """
    for name in list(os.environ):
        if name in _ISOLATED_ENV_VARS or name.startswith("REPOPULSE_"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def drain_tasks() -> Callable[[], Awaitable[None]]:
    """Return a coroutine function that waits until every other task on the loop is done.

    Used to await the API's background jobs without sleeping or polling; the timeout only
    turns a bug (a job that never finishes) into a failure instead of a hang.
    """

    async def drain() -> None:
        others = asyncio.all_tasks() - {asyncio.current_task()}
        await asyncio.wait_for(asyncio.gather(*others), timeout=10)

    return drain
