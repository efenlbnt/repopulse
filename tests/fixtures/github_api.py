"""respx helpers that serve the ``acme/rocket`` fixtures, plus the fixed test clock."""

from datetime import UTC, datetime

import httpx
import respx

from tests.fixtures import load_github_fixture

API = "https://api.github.com/repos/acme/rocket"
RATE_HEADERS = {
    "X-RateLimit-Limit": "5000",
    "X-RateLimit-Remaining": "4870",
    "X-RateLimit-Reset": "4102444800",
}
# Fixture scenario (see github/README.md): now = 2026-11-30, 90-day window from 2026-09-01.
FIXED_NOW = datetime(2026, 11, 30, tzinfo=UTC)


def fixed_clock() -> datetime:
    """Clock that always returns :data:`FIXED_NOW`."""
    return FIXED_NOW


def mock_github(router: respx.MockRouter) -> dict[str, respx.Route]:
    """Mock every endpoint ``fetch_snapshot`` calls with single-page fixtures."""
    endpoints = {
        "": "repo",
        "/commits": "commits_page1",
        "/pulls": "pulls_page1",
        "/issues": "issues",
        "/contributors": "contributors",
        "/releases": "releases",
    }
    return {
        suffix: router.get(f"{API}{suffix}").mock(
            return_value=httpx.Response(200, json=load_github_fixture(name), headers=RATE_HEADERS)
        )
        for suffix, name in endpoints.items()
    }
