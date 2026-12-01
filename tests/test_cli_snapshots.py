"""Snapshot tests of the CLI output (``--format json`` and the terminal table).

They catch unintended changes to the public JSON contract and visual regressions of
the Rich report. Regenerate after an intended change with::

    uv run pytest tests/test_cli_snapshots.py --snapshot-update

and review the diff of ``tests/__snapshots__/`` before committing it.

Determinism: "now" is pinned to the fixture scenario (``fixed_clock``), so the window
and ``meta.generated_at`` are stable. Two fields are pinned to placeholders *before*
rendering, so they are stable in the JSON and in the table footer alike:

- ``meta.elapsed_seconds`` - wall-clock time of the fetch, differs on every run.
- ``meta.tool_version`` - the package version; would otherwise break every snapshot on
  each release although nothing visible changed.

Pinning (instead of excluding) keeps both keys in the JSON snapshot, so a renamed or
dropped field still shows up as a diff.
"""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import respx
from rich.console import Console
from syrupy.assertion import SnapshotAssertion
from syrupy.extensions.json import JSONSnapshotExtension
from syrupy.extensions.single_file import SingleFileSnapshotExtension, WriteMode
from typer.testing import CliRunner

from repopulse import cli, service
from repopulse.cli import app
from repopulse.report import SCHEMA_VERSION, AnalysisReport, ComparisonReport
from tests.fixtures.github_api import fixed_clock, mock_github

runner = CliRunner()
SCHEMA_FILE = Path(__file__).parents[1] / "docs" / "schema" / "analysis-report.schema.json"
PINNED_ELAPSED_SECONDS = 1.5
PINNED_TOOL_VERSION = "0.0.0"
TERMINAL_WIDTH = 100


class TextSnapshotExtension(SingleFileSnapshotExtension):
    """One plain ``.txt`` file per snapshot: readable diffs of the terminal view."""

    _write_mode = WriteMode.TEXT
    file_extension = "txt"


@pytest.fixture
def json_snapshot(snapshot: SnapshotAssertion) -> SnapshotAssertion:
    return snapshot.use_extension(JSONSnapshotExtension)


@pytest.fixture
def text_snapshot(snapshot: SnapshotAssertion) -> SnapshotAssertion:
    return snapshot.use_extension(TextSnapshotExtension)


@pytest.fixture(autouse=True)
def deterministic_reports(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Fixed clock, pinned run metadata and an isolated cache for every test."""
    original: Callable[..., Any] = service.analyze_repository

    async def pinned(*args: Any, **kwargs: Any) -> AnalysisReport:
        kwargs["clock"] = fixed_clock  # ``analyze_repositories`` passes ``clock=None``
        report: AnalysisReport = await original(*args, **kwargs)
        meta = report.meta.model_copy(
            update={
                "elapsed_seconds": PINNED_ELAPSED_SECONDS,
                "tool_version": PINNED_TOOL_VERSION,
            }
        )
        return report.model_copy(update={"meta": meta})

    # ``analyze_repositories`` looks ``analyze_repository`` up in ``service`` at call time,
    # so patching it there pins ``compare`` too.
    monkeypatch.setattr(service, "analyze_repository", pinned)
    monkeypatch.setattr(cli, "analyze_repository", pinned)
    monkeypatch.setattr(cli, "analyze_repositories", service.analyze_repositories)
    monkeypatch.setenv("REPOPULSE_CACHE_PATH", str(tmp_path / "cache.sqlite3"))


@pytest.fixture
def with_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """A token enables review / first-response sampling (the full report)."""
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")


def _invoke(*args: str) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.stdout


def _plain(text: str) -> str:
    """Strip trailing spaces per line (Rich pads table rows to the full width).

    The pre-commit ``trailing-whitespace`` / ``end-of-file-fixer`` hooks would otherwise
    rewrite the committed ``.txt`` snapshots and make them fail. Trailing padding is
    invisible, so nothing of value is lost.
    """
    return "\n".join(line.rstrip() for line in text.splitlines()) + "\n"


# --- JSON ----------------------------------------------------------------------------------


@pytest.mark.usefixtures("with_token")
def test_analyze_json_with_token(
    respx_mock: respx.MockRouter, json_snapshot: SnapshotAssertion
) -> None:
    mock_github(respx_mock)

    stdout = _invoke("analyze", "acme/rocket", "--format", "json")

    assert json.loads(stdout) == json_snapshot


def test_analyze_json_without_token(
    respx_mock: respx.MockRouter, json_snapshot: SnapshotAssertion
) -> None:
    mock_github(respx_mock)

    stdout = _invoke("analyze", "acme/rocket", "--format", "json")

    data = json.loads(stdout)
    assert data["meta"]["sampling_disabled_reason"] is not None
    assert data == json_snapshot


@pytest.mark.usefixtures("with_token")
def test_compare_json(respx_mock: respx.MockRouter, json_snapshot: SnapshotAssertion) -> None:
    mock_github(respx_mock)

    # --no-cache: both analyses run concurrently against one fixture repo; without a cache
    # neither can observe the other's writes, so ``meta`` cannot depend on scheduling.
    stdout = _invoke("compare", "acme/rocket", "acme/rocket", "--format", "json", "--no-cache")

    assert json.loads(stdout) == json_snapshot


@pytest.mark.usefixtures("with_token")
def test_analyze_json_round_trips_and_matches_schema(respx_mock: respx.MockRouter) -> None:
    mock_github(respx_mock)
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))

    stdout = _invoke("analyze", "acme/rocket", "--format", "json")

    data = json.loads(stdout)
    assert data["schema_version"] == SCHEMA_VERSION == 1
    # Top-level keys are exactly the schema's properties, all required ones included.
    # (``schema_version`` and ``ai_summary`` have defaults, so Pydantic does not list them
    # under ``required``.)
    assert set(data) == set(schema["properties"])
    assert set(schema["required"]) <= set(data)
    assert set(data) - set(schema["required"]) == {"schema_version", "ai_summary"}
    report = AnalysisReport.model_validate_json(stdout)
    assert json.loads(report.model_dump_json()) == data


@pytest.mark.usefixtures("with_token")
def test_compare_json_round_trips(respx_mock: respx.MockRouter) -> None:
    mock_github(respx_mock)

    stdout = _invoke("compare", "acme/rocket", "acme/rocket", "--format", "json", "--no-cache")

    data = json.loads(stdout)
    assert set(data) == {"schema_version", "reports"}
    assert data["schema_version"] == SCHEMA_VERSION
    comparison = ComparisonReport.model_validate_json(stdout)
    assert json.loads(comparison.model_dump_json()) == data


# --- terminal ------------------------------------------------------------------------------


@pytest.fixture
def plain_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fixed-width, colourless stdout console, independent of the developer's terminal.

    ``cli.console`` is created at import time, so ``COLUMNS`` alone would not reach it.
    ``file`` stays unset: Rich then writes to whatever ``sys.stdout`` is - CliRunner's
    capture buffer during ``invoke``.
    """
    monkeypatch.setattr(
        cli,
        "console",
        Console(width=TERMINAL_WIDTH, color_system=None, force_terminal=False),
    )


@pytest.mark.usefixtures("with_token", "plain_console")
def test_analyze_table(respx_mock: respx.MockRouter, text_snapshot: SnapshotAssertion) -> None:
    mock_github(respx_mock)

    stdout = _invoke("analyze", "acme/rocket")

    assert "\x1b[" not in stdout
    assert max(len(line) for line in stdout.splitlines()) <= TERMINAL_WIDTH
    assert _plain(stdout) == text_snapshot


@pytest.mark.usefixtures("plain_console")
def test_analyze_table_without_token(
    respx_mock: respx.MockRouter, text_snapshot: SnapshotAssertion
) -> None:
    mock_github(respx_mock)

    stdout = _invoke("analyze", "acme/rocket")

    assert _plain(stdout) == text_snapshot


@pytest.mark.usefixtures("with_token", "plain_console")
def test_compare_table(respx_mock: respx.MockRouter, text_snapshot: SnapshotAssertion) -> None:
    mock_github(respx_mock)

    stdout = _invoke("compare", "acme/rocket", "acme/rocket", "--no-cache")

    assert _plain(stdout) == text_snapshot


@pytest.mark.usefixtures("with_token")
def test_analyze_table_output_file(
    respx_mock: respx.MockRouter, tmp_path: Path, text_snapshot: SnapshotAssertion
) -> None:
    """``--output`` renders through its own 120-column recorder, not ``cli.console``."""
    mock_github(respx_mock)
    target = tmp_path / "report.txt"

    _invoke("analyze", "acme/rocket", "--output", str(target))

    assert _plain(target.read_text(encoding="utf-8")) == text_snapshot
