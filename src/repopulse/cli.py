"""Command-line interface for RepoPulse."""

import re
from typing import Annotated

import typer
from rich.console import Console

from repopulse import __version__

app = typer.Typer(
    name="repopulse",
    help="Measure the pulse of any GitHub repository.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()

_REPO_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"repopulse {__version__}")
        raise typer.Exit()


def _validate_repo(value: str) -> str:
    if not _REPO_PATTERN.fullmatch(value) or value.split("/")[1] in {".", ".."}:
        raise typer.BadParameter(f"expected format 'owner/repo', got {value!r}")
    return value


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            help="Show the version and exit.",
            callback=_version_callback,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Measure the pulse of any GitHub repository."""


@app.command()
def analyze(
    repo: Annotated[
        str,
        typer.Argument(
            metavar="OWNER/REPO",
            help="Repository to analyze, e.g. 'fastapi/fastapi'.",
            callback=_validate_repo,
        ),
    ],
) -> None:
    """Analyze a GitHub repository and report its health metrics."""
    console.print(f"[yellow]Analysis of [bold]{repo}[/bold] is not implemented yet.[/yellow]")
