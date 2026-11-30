"""Shared pytest fixtures for RepoPulse."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from repopulse.config import get_settings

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
