"""Tests for the service layer that wires settings, cache and the GitHub client."""

from pathlib import Path

import pytest
import respx
from pydantic import SecretStr

from repopulse.config import Settings
from repopulse.service import fetch_repository
from tests.fixtures.github_api import SAMPLE_ROUTES, fixed_clock, mock_github


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(cache_path=tmp_path / "cache.sqlite3", github_token=SecretStr("ghp_test"))


@pytest.fixture
def anonymous_settings(tmp_path: Path) -> Settings:
    return Settings(cache_path=tmp_path / "cache.sqlite3", github_token=None)


def _sample_calls(routes: dict[str, respx.Route]) -> int:
    return sum(routes[suffix].call_count for suffix in SAMPLE_ROUTES)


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


async def test_token_enables_response_sampling_by_default(
    respx_mock: respx.MockRouter, settings: Settings
) -> None:
    routes = mock_github(respx_mock)

    result = await fetch_repository(
        "acme", "rocket", settings=settings, since_days=90, clock=fixed_clock
    )

    assert _sample_calls(routes) == len(SAMPLE_ROUTES)
    assert result.snapshot.response_sample_size == 100
    assert result.sampling_disabled_reason is None


async def test_without_token_default_sampling_is_disabled(
    respx_mock: respx.MockRouter, anonymous_settings: Settings
) -> None:
    routes = mock_github(respx_mock)

    result = await fetch_repository(
        "acme", "rocket", settings=anonymous_settings, since_days=90, clock=fixed_clock
    )

    assert _sample_calls(routes) == 0
    assert result.snapshot.response_sample_size == 0
    assert result.sampling_disabled_reason == "GITHUB_TOKEN is not set"


async def test_explicit_sample_size_is_honoured_without_token(
    respx_mock: respx.MockRouter, anonymous_settings: Settings
) -> None:
    routes = mock_github(respx_mock)

    result = await fetch_repository(
        "acme",
        "rocket",
        settings=anonymous_settings,
        since_days=90,
        response_sample_size=5,
        clock=fixed_clock,
    )

    assert _sample_calls(routes) == len(SAMPLE_ROUTES)
    assert result.snapshot.response_sample_size == 5
    assert result.sampling_disabled_reason is None


async def test_sample_size_zero_makes_no_sampling_requests(
    respx_mock: respx.MockRouter, settings: Settings
) -> None:
    routes = mock_github(respx_mock)

    result = await fetch_repository(
        "acme",
        "rocket",
        settings=settings,
        since_days=90,
        response_sample_size=0,
        clock=fixed_clock,
    )

    assert _sample_calls(routes) == 0
    assert result.sampling_disabled_reason is None


async def test_sample_size_comes_from_settings(
    respx_mock: respx.MockRouter, tmp_path: Path
) -> None:
    routes = mock_github(respx_mock)
    settings = Settings(
        cache_path=tmp_path / "cache.sqlite3",
        github_token=SecretStr("ghp_test"),
        response_sample_size=0,
    )

    result = await fetch_repository(
        "acme", "rocket", settings=settings, since_days=90, clock=fixed_clock
    )

    assert _sample_calls(routes) == 0
    assert result.sampling_disabled_reason is None
