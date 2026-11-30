"""Helpers for loading recorded-style GitHub API fixtures (see ``github/README.md``)."""

import json
from pathlib import Path
from typing import Any

GITHUB_FIXTURES_DIR = Path(__file__).parent / "github"


def load_github_fixture(name: str) -> Any:
    """Load ``tests/fixtures/github/<name>`` (``.json`` suffix optional) as decoded JSON."""
    filename = name if name.endswith(".json") else f"{name}.json"
    return json.loads((GITHUB_FIXTURES_DIR / filename).read_text(encoding="utf-8"))


def link_header(next_url: str | None, last_url: str | None = None) -> str:
    """Build a GitHub-style ``Link`` header; returns ``""`` when both URLs are ``None``."""
    parts = [
        f'<{url}>; rel="{rel}"' for url, rel in ((next_url, "next"), (last_url, "last")) if url
    ]
    return ", ".join(parts)
