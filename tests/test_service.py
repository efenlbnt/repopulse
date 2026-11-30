"""Tests for the service layer that wires settings, cache and the GitHub client."""

from pathlib import Path

import pytest
import respx

from repopulse.config import Settings
from repopulse.service import fetch_repository
from tests.fixtures.github_api import fixed_clock, mock_github


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(cache_path=tmp_path / "cache.sqlite3")


async def test_fetch_repository_returns_snapshot_and_rate_limit(
    respx_mock: respx.MockRouter, settings: Settings
) -> None:
    mock_github(respx_mock)

    result = await fetch_repository(
        "acme", "rocket", settings=settings, since_days=90, clock=fixed_clock
    )

    assert result.snapshot.repo.full_name == "acme/rocket"
    assert len(result.snapshot.commits) == 3
    assert len(result.snapshot.contributors) == 5
    assert result.rate_limit is not None
    assert (result.rate_limit.remaining, result.rate_limit.limit) == (4870, 5000)


async def test_second_run_is_served_from_cache(
    respx_mock: respx.MockRouter, settings: Settings
) -> None:
    routes = mock_github(respx_mock)

    first = await fetch_repository(
        "acme", "rocket", settings=settings, since_days=90, clock=fixed_clock
    )
    second = await fetch_repository(
        "acme", "rocket", settings=settings, since_days=90, clock=fixed_clock
    )

    assert all(route.call_count == 1 for route in routes.values())
    assert second.snapshot.model_dump(exclude={"fetched_at"}) == first.snapshot.model_dump(
        exclude={"fetched_at"}
    )
    assert second.rate_limit is None  # no network response in the second run
    assert settings.cache_path.exists()


async def test_no_cache_hits_network_every_time_and_creates_no_file(
    respx_mock: respx.MockRouter, settings: Settings
) -> None:
    routes = mock_github(respx_mock)

    for _ in range(2):
        await fetch_repository(
            "acme", "rocket", settings=settings, use_cache=False, since_days=90, clock=fixed_clock
        )

    assert all(route.call_count == 2 for route in routes.values())
    assert not settings.cache_path.exists()
