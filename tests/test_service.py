"""Tests for the service layer that wires settings, cache and the GitHub client."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr

from repopulse import __version__
from repopulse.ai import AISummary
from repopulse.ai.summarizer import AISummaryError
from repopulse.config import Settings
from repopulse.github import RepoNotFound
from repopulse.metrics import HealthWeights
from repopulse.progress import ProgressEvent
from repopulse.report import AnalysisReport
from repopulse.service import analyze_repositories, analyze_repository, fetch_repository
from tests.fixtures.github_api import FIXED_NOW, SAMPLE_ROUTES, fixed_clock, mock_github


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


async def test_since_datetime_takes_precedence(
    respx_mock: respx.MockRouter, settings: Settings
) -> None:
    mock_github(respx_mock)
    since = datetime(2026, 10, 1, tzinfo=UTC)

    result = await fetch_repository(
        "acme", "rocket", settings=settings, since=since, since_days=7, clock=fixed_clock
    )

    assert result.snapshot.since == since


async def test_window_defaults_to_settings_default_since_days(
    respx_mock: respx.MockRouter, tmp_path: Path
) -> None:
    mock_github(respx_mock)
    settings = Settings(cache_path=tmp_path / "cache.sqlite3", default_since_days=30)

    result = await fetch_repository("acme", "rocket", settings=settings, clock=fixed_clock)

    assert result.snapshot.since == datetime(2026, 10, 31, tzinfo=UTC)


async def test_on_progress_is_forwarded_to_the_client(
    respx_mock: respx.MockRouter, settings: Settings
) -> None:
    mock_github(respx_mock)
    events: list[ProgressEvent] = []

    await fetch_repository(
        "acme", "rocket", settings=settings, on_progress=events.append, clock=fixed_clock
    )

    assert {e.stage for e in events if e.done} >= {"repo", "commits", "pull_requests", "issues"}


async def test_analyze_repository_builds_report(
    respx_mock: respx.MockRouter, tmp_path: Path
) -> None:
    mock_github(respx_mock)
    settings = Settings(
        cache_path=tmp_path / "cache.sqlite3",
        github_token=SecretStr("ghp_test"),
        health_weights=HealthWeights(activity=50),
    )

    report = await analyze_repository("acme", "rocket", settings=settings, clock=fixed_clock)

    assert report.repo.full_name == "acme/rocket"
    assert report.window.until == FIXED_NOW
    assert report.meta.generated_at == FIXED_NOW
    assert report.meta.tool_version == __version__
    assert report.meta.cache_enabled is True
    assert report.meta.elapsed_seconds is not None
    assert (report.meta.rate_limit_remaining, report.meta.rate_limit_limit) == (4870, 5000)
    assert report.meta.sampling_disabled_reason is None
    assert {c.key: c.weight for c in report.health.components}["activity"] == 50


def test_version_is_read_from_the_installed_distribution() -> None:
    from importlib.metadata import version

    assert __version__ == version("gh-repopulse") != "0.0.0"


async def test_analyze_repository_without_clock_uses_current_utc_time(
    respx_mock: respx.MockRouter, anonymous_settings: Settings
) -> None:
    mock_github(respx_mock)
    before = datetime.now(UTC)

    report = await analyze_repository(
        "acme", "rocket", settings=anonymous_settings, use_cache=False, since_days=90
    )

    assert before <= report.meta.generated_at <= datetime.now(UTC)
    assert report.meta.cache_enabled is False
    assert report.meta.sampling_disabled_reason == "GITHUB_TOKEN is not set"


async def test_analyze_repository_from_cache_has_no_rate_limit(
    respx_mock: respx.MockRouter, settings: Settings
) -> None:
    mock_github(respx_mock)

    await analyze_repository("acme", "rocket", settings=settings, clock=fixed_clock)
    report = await analyze_repository("acme", "rocket", settings=settings, clock=fixed_clock)

    assert report.meta.rate_limit_remaining is None
    assert report.meta.rate_limit_limit is None


async def test_analyze_repositories_returns_reports_in_input_order(
    respx_mock: respx.MockRouter, settings: Settings
) -> None:
    mock_github(respx_mock)
    other = "https://api.github.com/repos/acme/other"
    respx_mock.get(other).mock(return_value=httpx.Response(404, json={"message": "Not Found"}))

    reports = await analyze_repositories(
        [("acme", "rocket"), ("acme", "rocket")], settings=settings, clock=fixed_clock
    )

    assert [r.repo.full_name for r in reports] == ["acme/rocket", "acme/rocket"]
    with pytest.raises(RepoNotFound):
        await analyze_repositories(
            [("acme", "rocket"), ("acme", "other")], settings=settings, clock=fixed_clock
        )


# --- AI summary ----------------------------------------------------------------------------

SUMMARY = AISummary(
    overview="Healthy.",
    strengths=["Fast reviews."],
    risks=["Bus factor 1."],
    recommendations=["Add a maintainer."],
    model="claude-opus-5-5",
    prompt_version="1",
)


@pytest.fixture
def ai_settings(tmp_path: Path) -> Settings:
    return Settings(
        cache_path=tmp_path / "cache.sqlite3",
        github_token=SecretStr("ghp_test"),
        anthropic_api_key=SecretStr("sk-ant-test"),
    )


@pytest.fixture
def ai_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[AnalysisReport, Settings]]:
    """Replace the summarizer (looked up at call time by the service) with a recording fake."""
    calls: list[tuple[AnalysisReport, Settings]] = []

    async def fake_summarize(report: AnalysisReport, settings: Settings) -> AISummary:
        calls.append((report, settings))
        return SUMMARY

    monkeypatch.setattr("repopulse.ai.summarizer.summarize", fake_summarize)
    return calls


async def test_analyze_repository_adds_ai_summary(
    respx_mock: respx.MockRouter,
    ai_settings: Settings,
    ai_calls: list[tuple[AnalysisReport, Settings]],
) -> None:
    mock_github(respx_mock)
    started: list[int] = []

    report = await analyze_repository(
        "acme",
        "rocket",
        settings=ai_settings,
        clock=fixed_clock,
        on_ai_start=lambda: started.append(len(ai_calls)),
    )

    assert report.ai_summary == SUMMARY
    assert started == [0]  # announced before the request
    [(summarized, settings)] = ai_calls
    assert settings is ai_settings
    assert summarized.ai_summary is None
    assert summarized.model_dump(exclude={"ai_summary"}) == report.model_dump(
        exclude={"ai_summary"}
    )


async def test_analyze_repository_without_api_key_skips_ai(
    respx_mock: respx.MockRouter,
    settings: Settings,
    ai_calls: list[tuple[AnalysisReport, Settings]],
) -> None:
    mock_github(respx_mock)
    events: list[str] = []

    report = await analyze_repository(
        "acme",
        "rocket",
        settings=settings,
        clock=fixed_clock,
        on_ai_start=lambda: events.append("start"),
        on_ai_error=events.append,
    )

    assert report.ai_summary is None
    assert ai_calls == []
    assert events == []


async def test_analyze_repository_no_ai_skips_ai(
    respx_mock: respx.MockRouter,
    ai_settings: Settings,
    ai_calls: list[tuple[AnalysisReport, Settings]],
) -> None:
    mock_github(respx_mock)
    events: list[str] = []

    report = await analyze_repository(
        "acme",
        "rocket",
        settings=ai_settings,
        clock=fixed_clock,
        no_ai=True,
        on_ai_start=lambda: events.append("start"),
    )

    assert report.ai_summary is None
    assert ai_calls == []
    assert events == []


@pytest.mark.parametrize("with_callback", [True, False])
async def test_analyze_repository_ai_error_returns_report_without_summary(
    respx_mock: respx.MockRouter,
    ai_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    with_callback: bool,
) -> None:
    mock_github(respx_mock)

    async def failing_summarize(report: AnalysisReport, settings: Settings) -> AISummary:
        raise AISummaryError("rate limited by the Anthropic API")

    monkeypatch.setattr("repopulse.ai.summarizer.summarize", failing_summarize)
    errors: list[str] = []

    report = await analyze_repository(
        "acme",
        "rocket",
        settings=ai_settings,
        clock=fixed_clock,
        on_ai_error=errors.append if with_callback else None,
    )

    assert report.repo.full_name == "acme/rocket"
    assert report.ai_summary is None
    assert errors == (["rate limited by the Anthropic API"] if with_callback else [])


async def test_analyze_repositories_never_writes_ai_summaries(
    respx_mock: respx.MockRouter,
    ai_settings: Settings,
    ai_calls: list[tuple[AnalysisReport, Settings]],
) -> None:
    mock_github(respx_mock)

    reports = await analyze_repositories(
        [("acme", "rocket"), ("acme", "rocket")], settings=ai_settings, clock=fixed_clock
    )

    assert [r.ai_summary for r in reports] == [None, None]
    assert ai_calls == []
