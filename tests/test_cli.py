"""Tests for the Typer command-line interface (flow: exit codes, streams, JSON, files).

Terminal rendering itself is covered by the ``report.terminal`` tests.
"""

import json
import runpy
import sys
import webbrowser
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import httpx
import pytest
import respx
from rich.console import Console
from typer.testing import CliRunner

from repopulse import __version__, cli, service
from repopulse.ai import AISummary
from repopulse.ai.summarizer import AISummaryError
from repopulse.cache import SqliteCache
from repopulse.cli import NEW_PAT_URL, app
from repopulse.config import Settings
from repopulse.github import GitHubError
from repopulse.progress import ProgressCallback, ProgressEvent
from repopulse.report import AnalysisReport, ComparisonReport
from tests.fixtures import link_header, load_github_fixture
from tests.fixtures.github_api import (
    API,
    FIXED_NOW,
    RATE_HEADERS,
    SAMPLE_ROUTES,
    fixed_clock,
    mock_github,
)

runner = CliRunner()
SCHEMA_FILE = Path(__file__).parents[1] / "docs" / "schema" / "analysis-report.schema.json"


@pytest.fixture(autouse=True)
def fixed_fetch_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin "now" to the fixture scenario so the 90-day window never depends on the real date."""
    monkeypatch.setattr(
        cli, "analyze_repository", partial(service.analyze_repository, clock=fixed_clock)
    )
    monkeypatch.setattr(
        cli, "analyze_repositories", partial(service.analyze_repositories, clock=fixed_clock)
    )


@pytest.fixture
def cache_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "cache" / "cache.sqlite3"
    monkeypatch.setenv("REPOPULSE_CACHE_PATH", str(path))
    return path


def _flat(text: str) -> str:
    """Undo Rich line wrapping."""
    return " ".join(text.split())


def _analyze_json(*args: str) -> AnalysisReport:
    result = runner.invoke(app, ["analyze", "acme/rocket", "--format", "json", *args])
    assert result.exit_code == 0, result.output
    return AnalysisReport.model_validate_json(result.stdout)


# --- app basics ---------------------------------------------------------------------------


def test_help_lists_commands() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    for command in ("analyze", "compare", "cache"):
        assert command in result.output


def test_no_args_shows_help() -> None:
    result = runner.invoke(app, [])

    assert result.exit_code == 2
    assert "Usage" in result.output


@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_version_prints_package_version(flag: str) -> None:
    result = runner.invoke(app, [flag])

    assert result.exit_code == 0
    assert __version__ in result.output


def test_python_dash_m_entry_point(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["repopulse", "--version"])

    with pytest.raises(SystemExit) as exc_info:
        runpy.run_module("repopulse", run_name="__main__", alter_sys=True)

    assert exc_info.value.code == 0
    assert __version__ in capsys.readouterr().out


# --- analyze: arguments --------------------------------------------------------------------


@pytest.mark.parametrize("repo", ["fastapi/fastapi", "octo-org/my.repo_name-2"])
def test_analyze_accepts_valid_repo(repo: str, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []

    async def fake_analyze(owner: str, name: str, **_: Any) -> Any:
        calls.append((owner, name))
        raise GitHubError("stop here")

    monkeypatch.setattr(cli, "analyze_repository", fake_analyze)

    result = runner.invoke(app, ["analyze", repo])

    assert result.exit_code == 1
    assert calls == [tuple(repo.split("/"))]


@pytest.mark.parametrize(
    "repo",
    [
        "fastapi",
        "fastapi/",
        "/fastapi",
        "owner/repo/extra",
        "-owner/repo",
        "own er/repo",
        "https://github.com/fastapi",
        "owner/.",
        "owner/..",
    ],
)
def test_analyze_rejects_invalid_repo(repo: str) -> None:
    result = runner.invoke(app, ["analyze", "--", repo])

    assert result.exit_code == 2


def test_analyze_accepts_github_link(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []

    async def fake_analyze(owner: str, name: str, **_: Any) -> Any:
        calls.append((owner, name))
        raise GitHubError("stop here")

    monkeypatch.setattr(cli, "analyze_repository", fake_analyze)

    result = runner.invoke(app, ["analyze", "https://github.com/fastapi/fastapi/tree/master/docs"])

    assert result.exit_code == 1
    assert calls == [("fastapi", "fastapi")]


def test_analyze_rejects_non_github_link(respx_mock: respx.MockRouter) -> None:
    result = runner.invoke(app, ["analyze", "https://gitlab.com/a/b"])

    assert result.exit_code == 2
    assert "github.com" in _flat(result.stderr)
    assert "Traceback" not in result.output
    assert not respx_mock.calls  # rejected before any request


def test_analyze_requires_repo_argument() -> None:
    result = runner.invoke(app, ["analyze"])

    assert result.exit_code == 2


def test_analyze_rejects_negative_sample_size() -> None:
    result = runner.invoke(app, ["analyze", "acme/rocket", "--sample-size", "-1"])

    assert result.exit_code == 2


@pytest.mark.parametrize("fmt", ["pdf", "csv"])
def test_analyze_rejects_unknown_format(fmt: str) -> None:
    result = runner.invoke(app, ["analyze", "acme/rocket", "--format", fmt])

    assert result.exit_code == 2


def test_since_days_option_was_removed() -> None:
    result = runner.invoke(app, ["analyze", "acme/rocket", "--since-days", "30"])

    assert result.exit_code == 2


# --- analyze: output -----------------------------------------------------------------------


def test_analyze_table_renders_report(respx_mock: respx.MockRouter, cache_path: Path) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0, result.output
    assert "acme/rocket" in result.stdout
    assert cache_path.exists()


def test_analyze_table_passes_report_to_renderer(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_github(respx_mock)
    rendered: list[AnalysisReport] = []
    monkeypatch.setattr(cli, "render_report", lambda _console, report: rendered.append(report))

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0, result.output
    assert [r.repo.full_name for r in rendered] == ["acme/rocket"]


def test_analyze_json_is_a_valid_report(respx_mock: respx.MockRouter, cache_path: Path) -> None:
    mock_github(respx_mock)
    # Follow pagination for commits (page 2 via the Link header).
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

    report = _analyze_json()

    assert report.repo.full_name == "acme/rocket"
    assert report.window.since.isoformat() == "2026-09-01T00:00:00+00:00"
    assert report.window.until == FIXED_NOW
    assert (report.data.commits, report.data.pull_requests, report.data.issues) == (5, 3, 4)
    assert report.data.merged_pull_requests == 1
    assert (report.data.contributors, report.data.releases) == (5, 2)
    assert report.meta.tool_version == __version__
    assert report.meta.cache_enabled is True
    assert (report.meta.rate_limit_remaining, report.meta.rate_limit_limit) == (4870, 5000)
    assert report.meta.elapsed_seconds is not None


def test_analyze_link_json_uses_normalized_name(
    respx_mock: respx.MockRouter, cache_path: Path
) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "https://github.com/acme/rocket", "--format", "json"])

    assert result.exit_code == 0, result.output
    assert AnalysisReport.model_validate_json(result.stdout).repo.full_name == "acme/rocket"


def test_analyze_link_table_shows_normalized_name(
    respx_mock: respx.MockRouter, cache_path: Path
) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "https://github.com/acme/rocket"])

    assert result.exit_code == 0, result.output
    assert "acme/rocket" in result.stdout
    assert "https://github.com/acme/rocket" not in _flat(result.stdout)


def test_analyze_json_stdout_is_pure_json_even_with_warnings(
    respx_mock: respx.MockRouter, cache_path: Path
) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket", "--format", "json"])

    assert result.exit_code == 0, result.output
    json.loads(result.stdout)  # nothing but JSON on stdout
    assert "GITHUB_TOKEN is not set" in result.stderr


def test_analyze_json_uses_health_weights_from_settings(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_github(respx_mock)
    monkeypatch.setenv("REPOPULSE_HEALTH_WEIGHTS__ACTIVITY", "42")

    report = _analyze_json()

    weights = {c.key: c.weight for c in report.health.components}
    assert weights["activity"] == 42


@pytest.mark.parametrize(
    ("since", "expected"),
    [
        ("30d", "2026-10-31T00:00:00+00:00"),
        ("4w", "2026-11-02T00:00:00+00:00"),
        ("2026-10-01", "2026-10-01T00:00:00+00:00"),
    ],
)
def test_analyze_since_sets_window(
    respx_mock: respx.MockRouter, cache_path: Path, since: str, expected: str
) -> None:
    mock_github(respx_mock)

    report = _analyze_json("--since", since)

    assert report.window.since.isoformat() == expected


def test_analyze_default_window_comes_from_settings(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_github(respx_mock)
    monkeypatch.setenv("REPOPULSE_DEFAULT_SINCE_DAYS", "30")

    report = _analyze_json()

    assert report.window.since.isoformat() == "2026-10-31T00:00:00+00:00"


def test_analyze_second_run_uses_cache(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")  # token -> sampling routes are hit too
    routes = mock_github(respx_mock)

    _analyze_json()
    second = _analyze_json()

    assert all(route.call_count == 1 for route in routes.values())
    assert second.meta.rate_limit_remaining is None  # no network response


def test_analyze_no_cache_creates_no_cache_file(
    respx_mock: respx.MockRouter, cache_path: Path
) -> None:
    mock_github(respx_mock)

    report = _analyze_json("--no-cache")

    assert report.meta.cache_enabled is False
    assert not cache_path.exists()


def test_analyze_output_json_file(
    respx_mock: respx.MockRouter, cache_path: Path, tmp_path: Path
) -> None:
    mock_github(respx_mock)
    target = tmp_path / "report.json"

    result = runner.invoke(
        app, ["analyze", "acme/rocket", "--format", "json", "--output", str(target)]
    )

    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert f"Report written to {target}" in _flat(result.stderr)
    assert AnalysisReport.model_validate_json(target.read_text(encoding="utf-8")).repo.full_name


def test_analyze_output_table_file_is_plain_text(
    respx_mock: respx.MockRouter, cache_path: Path, tmp_path: Path
) -> None:
    mock_github(respx_mock)
    target = tmp_path / "report.txt"

    result = runner.invoke(app, ["analyze", "acme/rocket", "-o", str(target)])

    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    text = target.read_text(encoding="utf-8")
    assert "acme/rocket" in text
    assert "\x1b[" not in text  # no ANSI escape codes
    assert max(len(line) for line in text.splitlines()) <= 120


def test_analyze_output_unwritable_file_exits_1(
    respx_mock: respx.MockRouter, cache_path: Path, tmp_path: Path
) -> None:
    mock_github(respx_mock)
    target = tmp_path / "missing-dir" / "report.json"

    result = runner.invoke(app, ["analyze", "acme/rocket", "-f", "json", "-o", str(target)])

    assert result.exit_code == 1
    assert "cannot write" in _flat(result.stderr)
    assert "Traceback" not in result.output


def test_analyze_html_defaults_to_owner_repo_file_in_cwd(
    respx_mock: respx.MockRouter,
    cache_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_github(respx_mock)
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["analyze", "acme/rocket", "--format", "html"])

    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert "Report written to acme-rocket-report.html" in _flat(result.stderr)
    html = (tmp_path / "acme-rocket-report.html").read_text(encoding="utf-8")
    assert html.lower().startswith("<!doctype html")  # the doctype is case-insensitive
    assert "acme/rocket" in html


def test_analyze_link_html_defaults_to_normalized_file_name(
    respx_mock: respx.MockRouter,
    cache_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_github(respx_mock)
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(
        app, ["analyze", "https://github.com/acme/rocket.git", "--format", "html"]
    )

    assert result.exit_code == 0, result.output
    assert "Report written to acme-rocket-report.html" in _flat(result.stderr)
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == ["acme-rocket-report.html"]


def test_analyze_html_output_file(
    respx_mock: respx.MockRouter, cache_path: Path, tmp_path: Path
) -> None:
    mock_github(respx_mock)
    target = tmp_path / "x.html"

    result = runner.invoke(app, ["analyze", "acme/rocket", "-f", "html", "--output", str(target)])

    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert f"Report written to {target}" in _flat(result.stderr)
    assert target.read_text(encoding="utf-8").lower().startswith("<!doctype html")
    assert not (tmp_path / "acme-rocket-report.html").exists()


def test_analyze_html_unwritable_file_exits_1(
    respx_mock: respx.MockRouter, cache_path: Path, tmp_path: Path
) -> None:
    mock_github(respx_mock)
    target = tmp_path / "missing-dir" / "report.html"

    result = runner.invoke(app, ["analyze", "acme/rocket", "-f", "html", "-o", str(target)])

    assert result.exit_code == 1
    assert "cannot write" in _flat(result.stderr)
    assert "Traceback" not in result.output
    assert result.stdout == ""


def test_analyze_output_message_shows_file_size(
    respx_mock: respx.MockRouter, cache_path: Path, tmp_path: Path
) -> None:
    mock_github(respx_mock)
    target = tmp_path / "report.json"

    result = runner.invoke(app, ["analyze", "acme/rocket", "-f", "json", "-o", str(target)])

    assert result.exit_code == 0, result.output
    size = target.stat().st_size
    assert 1000 <= size < 999_950  # the fixture report is a few kB
    assert f"Report written to {target} ({size / 1000:.1f} kB)" in _flat(result.stderr)


def test_analyze_html_dash_output_goes_to_stdout(
    respx_mock: respx.MockRouter,
    cache_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_github(respx_mock)
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["analyze", "acme/rocket", "-f", "html", "-o", "-"])

    assert result.exit_code == 0, result.output
    assert result.stdout.lower().startswith("<!doctype html")
    assert "Report written" not in result.stderr
    assert not (tmp_path / "acme-rocket-report.html").exists()
    assert not (tmp_path / "-").exists()


def test_analyze_json_dash_output_goes_to_stdout(
    respx_mock: respx.MockRouter, cache_path: Path
) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket", "-f", "json", "-o", "-"])

    assert result.exit_code == 0, result.output
    assert AnalysisReport.model_validate_json(result.stdout).repo.full_name == "acme/rocket"
    assert "Report written" not in result.stderr


def test_analyze_table_dash_output_is_plain_text(
    respx_mock: respx.MockRouter, cache_path: Path
) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket", "-o", "-"])

    assert result.exit_code == 0, result.output
    assert "acme/rocket" in result.stdout
    assert "\x1b[" not in result.stdout  # no ANSI escape codes, as in a file
    assert max(len(line) for line in result.stdout.splitlines()) <= 120
    assert "Report written" not in result.stderr


@pytest.fixture
def opened_urls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record ``webbrowser.open`` calls instead of launching a real browser."""
    urls: list[str] = []

    def fake_open(url: str) -> bool:
        urls.append(url)
        return True

    monkeypatch.setattr(webbrowser, "open", fake_open)
    return urls


def test_analyze_html_open_opens_report_in_browser(
    respx_mock: respx.MockRouter,
    cache_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    opened_urls: list[str],
) -> None:
    mock_github(respx_mock)
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["analyze", "acme/rocket", "-f", "html", "--open"])

    assert result.exit_code == 0, result.output
    report = tmp_path / "acme-rocket-report.html"
    assert report.exists()
    assert opened_urls == [report.resolve().as_uri()]


@pytest.mark.parametrize("fmt", ["table", "json"])
def test_analyze_open_requires_html_format(
    respx_mock: respx.MockRouter, cache_path: Path, opened_urls: list[str], fmt: str
) -> None:
    result = runner.invoke(app, ["analyze", "acme/rocket", "--format", fmt, "--open"])

    assert result.exit_code == 2
    assert "requires --format html" in _flat(result.stderr)
    assert not respx_mock.calls  # rejected before any request
    assert opened_urls == []


def test_analyze_open_rejects_stdout_output(
    respx_mock: respx.MockRouter, cache_path: Path, opened_urls: list[str]
) -> None:
    result = runner.invoke(app, ["analyze", "acme/rocket", "-f", "html", "-o", "-", "--open"])

    assert result.exit_code == 2
    assert "cannot open a report written to stdout" in _flat(result.stderr)
    assert not respx_mock.calls  # rejected before any request
    assert opened_urls == []
    assert result.stdout == ""


def _browser_returns_false(url: str) -> bool:
    return False


def _browser_raises(url: str) -> bool:
    raise webbrowser.Error("could not locate runnable browser")


@pytest.mark.parametrize("fake_open", [_browser_returns_false, _browser_raises])
def test_analyze_open_failure_warns_and_exits_0(
    respx_mock: respx.MockRouter,
    cache_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_open: Callable[[str], bool],
) -> None:
    mock_github(respx_mock)
    monkeypatch.setattr(webbrowser, "open", fake_open)
    target = tmp_path / "r.html"

    result = runner.invoke(
        app, ["analyze", "acme/rocket", "-f", "html", "-o", str(target), "--open"]
    )

    assert result.exit_code == 0, result.output
    assert target.exists()
    assert result.stdout == ""
    assert f"Could not open a browser; open {target} manually." in _flat(result.stderr)


class _FakeProgress:
    instances: list["_FakeProgress"] = []  # noqa: RUF012 - test bookkeeping

    def __init__(self, console: Console, label: str) -> None:
        self.label = label
        self.events: list[ProgressEvent] = []
        self.entered = self.exited = False
        _FakeProgress.instances.append(self)

    @property
    def callback(self) -> ProgressCallback:
        return self.events.append

    def __enter__(self) -> Self:
        self.entered = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.exited = True


@pytest.fixture
def fake_progress(monkeypatch: pytest.MonkeyPatch) -> list[_FakeProgress]:
    _FakeProgress.instances = []
    monkeypatch.setattr(cli, "FetchProgress", _FakeProgress)
    monkeypatch.setattr(cli, "err_console", Console(stderr=True, force_terminal=True))
    return _FakeProgress.instances


def test_analyze_shows_progress_on_terminal(
    respx_mock: respx.MockRouter, cache_path: Path, fake_progress: list[_FakeProgress]
) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0, result.output
    [progress] = fake_progress
    assert progress.label == "acme/rocket"
    assert progress.entered and progress.exited
    assert {event.stage for event in progress.events} >= {"repo", "commits"}


def test_analyze_html_shows_progress_on_terminal(
    respx_mock: respx.MockRouter,
    cache_path: Path,
    tmp_path: Path,
    fake_progress: list[_FakeProgress],
) -> None:
    mock_github(respx_mock)

    result = runner.invoke(
        app, ["analyze", "acme/rocket", "-f", "html", "-o", str(tmp_path / "r.html")]
    )

    assert result.exit_code == 0, result.output
    [progress] = fake_progress
    assert progress.entered and progress.exited


def test_analyze_json_shows_no_progress(
    respx_mock: respx.MockRouter, cache_path: Path, fake_progress: list[_FakeProgress]
) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket", "--format", "json"])

    assert result.exit_code == 0, result.output
    assert fake_progress == []


def test_analyze_without_terminal_shows_no_progress(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_github(respx_mock)
    created: list[str] = []
    monkeypatch.setattr(cli, "FetchProgress", lambda _console, label: created.append(label))

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0, result.output
    assert created == []


# --- analyze: tokens, sampling and warnings ------------------------------------------------


def test_analyze_warns_without_token(respx_mock: respx.MockRouter, cache_path: Path) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0
    stderr = _flat(result.stderr)
    assert "GITHUB_TOKEN is not set" in stderr
    assert NEW_PAT_URL in stderr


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
    assert SAMPLING_WARNING in _flat(result.stderr)


def test_analyze_with_token_samples_responses(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    routes = mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0, result.output
    assert _sample_calls(routes) == len(SAMPLE_ROUTES)
    assert SAMPLING_WARNING not in _flat(result.stderr)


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
    stderr = _flat(result.stderr)
    assert "GITHUB_TOKEN is not set" in stderr  # rate-limit warning still shown
    assert SAMPLING_WARNING not in stderr
    assert "will likely hit the rate limit" in stderr


def test_analyze_sends_token_and_skips_warning(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    routes = mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0
    assert "GITHUB_TOKEN is not set" not in result.stderr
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


# --- analyze: GitHub errors ----------------------------------------------------------------

RATE_LIMITED = httpx.Response(
    403,
    json=load_github_fixture("rate_limited"),
    headers={
        "X-RateLimit-Limit": "60",
        "X-RateLimit-Remaining": "0",
        "X-RateLimit-Reset": "4102444800",  # 2100-01-01: far beyond max wait
    },
)


@pytest.mark.parametrize(
    ("response", "messages"),
    [
        (
            httpx.Response(404, json=load_github_fixture("not_found")),
            ["'acme/rocket' was not found"],
        ),
        (RATE_LIMITED, ["rate limit exceeded; it resets at 2100-01-01", NEW_PAT_URL]),
        (httpx.Response(500, json={"message": "Server Error"}), ["HTTP 500"]),
    ],
    ids=["not-found", "rate-limited", "server-error"],
)
@pytest.mark.parametrize("fmt", ["table", "json"])
def test_analyze_github_errors_exit_1(
    respx_mock: respx.MockRouter,
    cache_path: Path,
    response: httpx.Response,
    messages: list[str],
    fmt: str,
) -> None:
    respx_mock.get(API).mock(return_value=response)

    result = runner.invoke(app, ["analyze", "acme/rocket", "--format", fmt])

    assert result.exit_code == 1
    stderr = _flat(result.stderr)
    assert "Error:" in stderr
    for message in messages:
        assert message in stderr
    assert "Traceback" not in result.output
    assert result.stdout == ""


def test_analyze_bad_token_explains_how_to_get_a_new_one(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_expired")
    respx_mock.get(API).mock(return_value=httpx.Response(401, json={"message": "Bad credentials"}))

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 1
    stderr = _flat(result.stderr)
    assert "rejected GITHUB_TOKEN (invalid or expired)" in stderr
    assert NEW_PAT_URL in stderr
    assert "read-only access to public repositories is enough" in stderr
    assert "ghp_expired" not in result.output
    assert result.stdout == ""


def test_analyze_rate_limited_with_token_has_no_token_hint(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    respx_mock.get(API).mock(return_value=RATE_LIMITED)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 1
    assert "resets at 2100-01-01" in _flat(result.stderr)
    assert NEW_PAT_URL not in _flat(result.stderr)


# --- analyze: AI summary -------------------------------------------------------------------

AI_SUMMARY = AISummary(
    overview="Healthy.",
    strengths=["Fast reviews."],
    risks=["Bus factor 1."],
    recommendations=["Add a maintainer."],
    model="claude-opus-5-5",
    prompt_version="1",
)


@pytest.fixture
def ai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")


@pytest.fixture
def ai_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the summarizer (imported lazily by the service) with a recording fake."""
    calls: list[str] = []

    async def fake_summarize(report: AnalysisReport, settings: Settings) -> AISummary:
        calls.append(report.repo.full_name)
        return AI_SUMMARY

    monkeypatch.setattr("repopulse.ai.summarizer.summarize", fake_summarize)
    return calls


def test_analyze_json_contains_ai_summary(
    respx_mock: respx.MockRouter, cache_path: Path, ai_key: None, ai_calls: list[str]
) -> None:
    mock_github(respx_mock)

    report = _analyze_json()

    assert report.ai_summary == AI_SUMMARY
    assert ai_calls == ["acme/rocket"]


def test_analyze_no_ai_skips_summary(
    respx_mock: respx.MockRouter, cache_path: Path, ai_key: None, ai_calls: list[str]
) -> None:
    mock_github(respx_mock)

    report = _analyze_json("--no-ai")

    assert report.ai_summary is None
    assert ai_calls == []


def test_analyze_without_api_key_skips_ai_silently(
    respx_mock: respx.MockRouter, cache_path: Path, ai_calls: list[str]
) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["analyze", "acme/rocket", "--format", "json"])

    assert result.exit_code == 0, result.output
    assert AnalysisReport.model_validate_json(result.stdout).ai_summary is None
    assert ai_calls == []
    assert "AI summary" not in result.stderr
    assert "ANTHROPIC_API_KEY" not in result.stderr


@pytest.mark.parametrize("fmt", ["table", "json"])
def test_analyze_ai_error_warns_and_exits_0(
    respx_mock: respx.MockRouter,
    cache_path: Path,
    ai_key: None,
    monkeypatch: pytest.MonkeyPatch,
    fmt: str,
) -> None:
    mock_github(respx_mock)

    async def failing_summarize(report: AnalysisReport, settings: Settings) -> AISummary:
        raise AISummaryError("rate limited by the Anthropic API")

    monkeypatch.setattr("repopulse.ai.summarizer.summarize", failing_summarize)

    result = runner.invoke(app, ["analyze", "acme/rocket", "--format", fmt])

    assert result.exit_code == 0, result.output
    assert "AI summary skipped: rate limited by the Anthropic API" in _flat(result.stderr)
    if fmt == "json":
        assert AnalysisReport.model_validate_json(result.stdout).ai_summary is None
    else:
        assert "acme/rocket" in result.stdout


def test_analyze_on_terminal_ends_progress_before_ai_summary(
    respx_mock: respx.MockRouter,
    cache_path: Path,
    ai_key: None,
    fake_progress: list[_FakeProgress],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_github(respx_mock)
    progress_done: list[bool] = []

    async def fake_summarize(report: AnalysisReport, settings: Settings) -> AISummary:
        progress_done.append(fake_progress[0].exited)
        return AI_SUMMARY

    monkeypatch.setattr("repopulse.ai.summarizer.summarize", fake_summarize)

    result = runner.invoke(app, ["analyze", "acme/rocket"])

    assert result.exit_code == 0, result.output
    # Rich shows one live display at a time: the fetch progress must be gone already.
    assert progress_done == [True]
    assert "Writing AI summary" in result.stderr


# --- JSON schema ---------------------------------------------------------------------------


def test_schema_file_is_up_to_date() -> None:
    expected = AnalysisReport.model_json_schema()

    actual = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))

    assert actual == expected, (
        "docs/schema/analysis-report.schema.json is stale; regenerate it with: "
        'uv run python -c "import json; from repopulse.report import AnalysisReport; '
        'print(json.dumps(AnalysisReport.model_json_schema(), indent=2, ensure_ascii=False))" '
        "> docs/schema/analysis-report.schema.json"
    )


# --- compare -------------------------------------------------------------------------------


@pytest.mark.parametrize("repos", [["acme/rocket"], ["a/b", "c/d", "e/f"], ["acme/rocket", "x"]])
def test_compare_requires_two_valid_repos(repos: list[str]) -> None:
    result = runner.invoke(app, ["compare", *repos])

    assert result.exit_code == 2


def test_compare_rejects_html_format(
    respx_mock: respx.MockRouter, cache_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["compare", "acme/rocket", "acme/rocket", "--format", "html"])

    assert result.exit_code == 2
    assert "'html' is not one of" in _flat(result.stderr)
    assert "Traceback" not in result.output
    assert result.stdout == ""
    assert not respx_mock.calls  # rejected before any request
    assert list(tmp_path.iterdir()) == []


def test_compare_json(respx_mock: respx.MockRouter, cache_path: Path) -> None:
    routes = mock_github(respx_mock)

    result = runner.invoke(
        app,
        ["compare", "acme/rocket", "acme/rocket", "--format", "json", "--since", "30d"],
    )

    assert result.exit_code == 0, result.output
    comparison = ComparisonReport.model_validate_json(result.stdout)
    assert json.loads(result.stdout)["schema_version"] == 1
    assert [r.repo.full_name for r in comparison.reports] == ["acme/rocket", "acme/rocket"]
    assert all(
        r.window.since.isoformat() == "2026-10-31T00:00:00+00:00" for r in comparison.reports
    )
    assert routes[""].call_count >= 1


def test_compare_accepts_github_links(respx_mock: respx.MockRouter, cache_path: Path) -> None:
    mock_github(respx_mock)

    result = runner.invoke(
        app,
        [
            "compare",
            "https://github.com/acme/rocket",
            "git@github.com:acme/rocket.git",
            "--format",
            "json",
        ],
    )

    assert result.exit_code == 0, result.output
    comparison = ComparisonReport.model_validate_json(result.stdout)
    assert [r.repo.full_name for r in comparison.reports] == ["acme/rocket", "acme/rocket"]


def test_compare_rejects_non_github_link(respx_mock: respx.MockRouter) -> None:
    result = runner.invoke(app, ["compare", "acme/rocket", "https://gitlab.com/a/b"])

    assert result.exit_code == 2
    assert "github.com" in _flat(result.stderr)
    assert not respx_mock.calls


def test_compare_table_passes_both_reports_to_renderer(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_github(respx_mock)
    rendered: list[Sequence[AnalysisReport]] = []
    monkeypatch.setattr(
        cli, "render_comparison", lambda _console, reports: rendered.append(reports)
    )

    result = runner.invoke(app, ["compare", "acme/rocket", "acme/rocket", "--no-cache"])

    assert result.exit_code == 0, result.output
    [reports] = rendered
    assert len(reports) == 2
    assert not cache_path.exists()


def test_compare_table_renders(respx_mock: respx.MockRouter, cache_path: Path) -> None:
    mock_github(respx_mock)

    result = runner.invoke(app, ["compare", "acme/rocket", "acme/rocket"])

    assert result.exit_code == 0, result.output
    assert "acme/rocket" in result.stdout


def test_compare_github_error_exits_1(respx_mock: respx.MockRouter, cache_path: Path) -> None:
    respx_mock.get(API).mock(return_value=httpx.Response(404, json={"message": "Not Found"}))

    result = runner.invoke(app, ["compare", "acme/rocket", "acme/rocket", "-f", "json"])

    assert result.exit_code == 1
    assert "was not found" in _flat(result.stderr)
    assert result.stdout == ""


# --- cache ---------------------------------------------------------------------------------


def test_cache_path_prints_configured_path(cache_path: Path) -> None:
    result = runner.invoke(app, ["cache", "path"])

    assert result.exit_code == 0
    assert result.stdout.strip() == str(cache_path)


def test_cache_clear_without_cache_is_friendly(cache_path: Path) -> None:
    result = runner.invoke(app, ["cache", "clear"])

    assert result.exit_code == 0
    assert "nothing to clear" in _flat(result.stdout)


def test_cache_clear_removes_cache_files(cache_path: Path) -> None:
    with SqliteCache(cache_path):
        pass
    assert cache_path.exists()

    result = runner.invoke(app, ["cache", "clear"])

    assert result.exit_code == 0, result.output
    assert "Cleared the response cache" in _flat(result.stdout)
    assert str(cache_path) in _flat(result.stdout)
    assert not any(cache_path.parent.iterdir())


def test_analyze_after_cache_clear_fetches_from_network_again(
    respx_mock: respx.MockRouter, cache_path: Path
) -> None:
    routes = mock_github(respx_mock)
    _analyze_json()

    cleared = runner.invoke(app, ["cache", "clear"])
    report = _analyze_json()

    assert cleared.exit_code == 0, cleared.output
    assert routes[""].call_count == 2
    assert report.meta.rate_limit_remaining == 4870  # came from the network, not the cache


def test_cache_clear_failure_exits_1(cache_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with SqliteCache(cache_path):
        pass

    def fail(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "unlink", fail)

    result = runner.invoke(app, ["cache", "clear"])

    assert result.exit_code == 1
    assert "cannot delete" in _flat(result.stderr)
    assert "Permission denied" in _flat(result.stderr)


def test_cache_without_subcommand_shows_help() -> None:
    result = runner.invoke(app, ["cache"])

    assert result.exit_code == 2
    assert "clear" in result.output


def test_compare_on_terminal_shows_status_and_renders(
    respx_mock: respx.MockRouter, cache_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_github(respx_mock)
    monkeypatch.setattr(cli, "err_console", Console(stderr=True, force_terminal=True))

    result = runner.invoke(app, ["compare", "acme/rocket", "acme/rocket", "--no-cache"])

    assert result.exit_code == 0, result.output
    assert "acme/rocket" in result.stdout


@pytest.mark.parametrize(
    ("name", "value", "fragment"),
    [
        ("REPOPULSE_HEALTH_WEIGHTS__FOO", "3", "health_weights.foo"),
        ("REPOPULSE_CACHE_TTL_SECONDS", "-1", "cache_ttl_seconds"),
    ],
)
@pytest.mark.parametrize("command", [["analyze", "acme/rocket"], ["cache", "path"]])
def test_invalid_configuration_is_a_friendly_error(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str, fragment: str, command: list[str]
) -> None:
    monkeypatch.setenv(name, value)

    result = runner.invoke(app, command)

    assert result.exit_code == 1
    stderr = " ".join(result.stderr.split())
    assert "invalid configuration" in stderr
    assert fragment in stderr
    assert "Traceback" not in result.output
