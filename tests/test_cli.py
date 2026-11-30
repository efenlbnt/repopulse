"""Tests for the Typer command-line interface."""

import runpy
import sys

import pytest
from typer.testing import CliRunner

from repopulse import __version__
from repopulse.cli import app

runner = CliRunner()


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


@pytest.mark.parametrize("repo", ["fastapi/fastapi", "octo-org/my.repo_name-2"])
def test_analyze_accepts_valid_repo(repo: str) -> None:
    result = runner.invoke(app, ["analyze", repo])

    assert result.exit_code == 0
    assert "not implemented yet" in result.output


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
