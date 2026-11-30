"""Tests for the Typer command-line interface."""

import re
import runpy
import sys
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from typer.testing import CliRunner

from repopulse import __version__, cli
from repopulse.cli import app
from repopulse.github import GitHubError
from repopulse.service import fetch_repository
from tests.fixtures import link_header, load_github_fixture
from tests.fixtures.github_api import (
    API,
    RATE_HEADERS,
    SAMPLE_ROUTES,
    fixed_clock,
    mock_github,
)

runner = CliRunner()


@pytest.fixture(autouse=True)
def fixed_fetch_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin "now" to the fixture scenario so the 90-day window never depends on the real date."""
    monkeypatch.setattr(cli, "fetch_repository", partial(fetch_repository, clock=fixed_clock))


def test_help_lists_analyze_command() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "analyze" in result.output


def test_no_args_shows_help() -> None:
    result = runner.invoke(app, [])

    assert result.exit_code == 2
    assert "Usage" in result.output


@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_version_prints_package_version(flag: str) -> None:
    result = runner.invoke(app, [flag])

    assert result.exit_code == 0
    assert __version__ in result.output


@pytest.fixture
def cache_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "cache" / "cache.sqlite3"
    monkeypatch.setenv("REPOPULSE_CACHE_PATH", str(path))
    return path


@pytest.mark.parametrize("repo", ["fastapi/fastapi", "octo-org/my.repo_name-2"])
def test_analyze_accepts_valid_repo(repo: str, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []

    async def fake_fetch(owner: str, name: str, **_: Any) -> Any:
        calls.append((owner, name))
        raise GitHubError("stop here")

    monkeypatch.setattr(cli, "fetch_repository", fake_fetch)

    result = runner.invoke(app, ["analyze", repo])

    assert result.exit_code == 1
    assert calls == [tuple(repo.split("/"))]


def test_analyze_prints_counts(respx_mock: respx.MockRouter, cache_path: Path) -> None:
    mock_github(respx_mock)
    # Follow pagination for commits and pull requests (page 2 via the Link header).
    respx_mock.get(f"{API}/commits").mock(
        side_effect=[
            httpx.Response(
                200,
                json=load_github_fixture("commits_page1"),
                headers={"Link": link_header(f"{API}/commits?page=2"), **RATE_HEADERS},
            ),
            httpx.Response(200, json=load_github_fixture("commits_page2"), headers=RATE_HEADERS),
        ]
    )

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "acme/rocket" in out
    assert "Window: 2026-09-01 → 2026-11-30" in out
    assert re.search(r"Commits\s+│\s+5\s", out)
    assert re.search(r"Pull requests\s+│\s+3 \(1 merged\)", out)
    assert re.search(r"Issues\s+│\s+4\s", out)
    assert re.search(r"Contributors\s+│\s+5\s", out)
    assert re.search(r"Releases\s+│\s+2\s", out)  # v1.1.0 predates the window
    assert "Fetched in" in out
    assert "cache: on" in out
    assert "API rate limit: 4870/5000" in out
    assert cache_path.exists()


def test_analyze_second_run_uses_cache(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")  # token -> sampling routes are hit too
    routes = mock_github(respx_mock)

    first = runner.invoke(app, ["analyze", "acme/rocket"])
    second = runner.invoke(app, ["analyze", "acme/rocket"])

    assert first.exit_code == second.exit_code == 0
    assert all(route.call_count == 1 for route in routes.values())
    assert "API rate limit" not in second.stdout


def test_analyze_no_cache_creates_no_cache_file(
    respx_mock: respx.MockRouter, cache_path: Path
) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket", "--no-cache"])

    assert result.exit_code == 0, result.output
    assert "cache: off" in result.stdout
    assert not cache_path.exists()


def test_analyze_warns_without_token(respx_mock: respx.MockRouter, cache_path: Path) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0
    assert "GITHUB_TOKEN is not set" in result.stderr
    assert "GITHUB_TOKEN" not in result.stdout


SAMPLING_WARNING = "Review/response sampling is disabled without a token (set GITHUB_TOKEN)."


def _sample_calls(routes: dict[str, respx.Route]) -> int:
    return sum(routes[suffix].call_count for suffix in SAMPLE_ROUTES)


def test_analyze_without_token_disables_sampling(
    respx_mock: respx.MockRouter, cache_path: Path
) -> None:
    routes = mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0, result.output
    assert _sample_calls(routes) == 0
    assert SAMPLING_WARNING in " ".join(result.stderr.split())


def test_analyze_with_token_samples_responses(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    routes = mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0, result.output
    assert _sample_calls(routes) == len(SAMPLE_ROUTES)
    assert "sampling" not in result.output


def test_analyze_sample_size_zero_makes_no_sampling_requests(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    routes = mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket", "--sample-size", "0"])

    assert result.exit_code == 0, result.output
    assert _sample_calls(routes) == 0


def test_analyze_explicit_sample_size_is_honoured_without_token(
    respx_mock: respx.MockRouter, cache_path: Path
) -> None:
    routes = mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket", "--sample-size", "5"])

    assert result.exit_code == 0, result.output
    assert _sample_calls(routes) == len(SAMPLE_ROUTES)
    assert "GITHUB_TOKEN is not set" in result.stderr  # rate-limit warning still shown
    assert "sampling" not in result.stderr
    assert "will likely hit the rate limit" in " ".join(result.stderr.split())


def test_analyze_rejects_negative_sample_size() -> None:
    result = runner.invoke(app, ["analyze", "acme/rocket", "--sample-size", "-1"])

    assert result.exit_code == 2


def test_analyze_sends_token_and_skips_warning(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    routes = mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0
    assert "GITHUB_TOKEN" not in result.output
    assert routes[""].calls.last.request.headers["Authorization"] == "Bearer ghp_test"


def test_analyze_reports_rate_limit_wait(respx_mock: respx.MockRouter, cache_path: Path) -> None:
    mock_github(respx_mock)
    respx_mock.get(API).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(200, json=load_github_fixture("repo"), headers=RATE_HEADERS),
        ]
    )

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0, result.output
    assert "waiting 0s before retrying" in result.stderr


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(404, json=load_github_fixture("not_found")), "was not found"),
        (httpx.Response(401, json={"message": "Bad credentials"}), "rejected the access token"),
        (
            httpx.Response(
                403,
                json=load_github_fixture("rate_limited"),
                headers={
                    "X-RateLimit-Limit": "60",
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": "4102444800",  # 2100-01-01: far beyond max wait
                },
            ),
            "rate limit exceeded; it resets at 2100-01-01",
        ),
        (httpx.Response(500, json={"message": "Server Error"}), "HTTP 500"),
    ],
    ids=["not-found", "bad-token", "rate-limited", "server-error"],
)
def test_analyze_github_errors_exit_1(
    respx_mock: respx.MockRouter, cache_path: Path, response: httpx.Response, message: str
) -> None:
    respx_mock.get(API).mock(return_value=response)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 1
    assert message in " ".join(result.stderr.split())  # undo Rich line wrapping
    assert "Traceback" not in result.output
    assert result.stdout == ""


@pytest.mark.parametrize("days", ["0", "-5"])
def test_analyze_rejects_non_positive_since_days(days: str) -> None:
    result = runner.invoke(app, ["analyze", "acme/rocket", "--since-days", days])

    assert result.exit_code == 2


@pytest.mark.parametrize(
    "repo",
    [
        "fastapi",
        "fastapi/",
        "/fastapi",
        "owner/repo/extra",
        "-owner/repo",
        "own er/repo",
        "https://github.com/fastapi/fastapi",
        "owner/.",
        "owner/..",
    ],
)
def test_analyze_rejects_invalid_repo(repo: str) -> None:
    result = runner.invoke(app, ["analyze", "--", repo])

    assert result.exit_code == 2


def test_analyze_requires_repo_argument() -> None:
    result = runner.invoke(app, ["analyze"])

    assert result.exit_code == 2


def test_python_dash_m_entry_point(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["repopulse", "--version"])

    with pytest.raises(SystemExit) as exc_info:
        runpy.run_module("repopulse", run_name="__main__", alter_sys=True)

    assert exc_info.value.code == 0
    assert __version__ in capsys.readouterr().out
