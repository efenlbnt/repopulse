"""Command-line interface for RepoPulse."""

import asyncio
import re
import time
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from repopulse import __version__
from repopulse.config import get_settings
from repopulse.github import GitHubError
from repopulse.service import FetchResult, fetch_repository

app = typer.Typer(
    name="repopulse",
    help="Measure the pulse of any GitHub repository.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()
err_console = Console(stderr=True)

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
    since_days: Annotated[
        int | None,
        typer.Option(
            "--since-days",
            min=1,
            help="Analysis window in days (default: REPOPULSE_DEFAULT_SINCE_DAYS, i.e. 90).",
            show_default=False,
        ),
    ] = None,
    sample_size: Annotated[
        int | None,
        typer.Option(
            "--sample-size",
            min=0,
            help=(
                "Number of most recent PRs/issues whose reviews and comments are fetched "
                "(0 disables; default: REPOPULSE_RESPONSE_SAMPLE_SIZE, i.e. 100, "
                "or 0 without a token)."
            ),
            show_default=False,
        ),
    ] = None,
    no_cache: Annotated[
        bool,
        typer.Option("--no-cache", help="Bypass the local response cache."),
    ] = False,
) -> None:
    """Analyze a GitHub repository and report its health metrics."""
    settings = get_settings()
    owner, name = repo.split("/")
    days = since_days if since_days is not None else settings.default_since_days
    if settings.github_token is None:
        err_console.print(
            "[yellow]GITHUB_TOKEN is not set: unauthenticated requests are limited to "
            "60 per hour.[/yellow]"
        )
        if sample_size:
            err_console.print(
                f"[yellow]--sample-size {sample_size} without a token needs up to "
                f"{2 * sample_size} extra requests and will likely hit the rate limit.[/yellow]"
            )

    def on_wait(seconds: float, reason: str) -> None:
        err_console.print(f"[yellow]{reason}; waiting {seconds:.0f}s before retrying...[/yellow]")

    started = time.perf_counter()
    try:
        with err_console.status(f"Fetching {repo} (last {days} days)..."):
            result = asyncio.run(
                fetch_repository(
                    owner,
                    name,
                    settings=settings,
                    use_cache=not no_cache,
                    since_days=days,
                    response_sample_size=sample_size,
                    on_rate_limit_wait=on_wait,
                )
            )
    except GitHubError as exc:
        err_console.print(f"[red]Error:[/red] {exc.message}", highlight=False)
        raise typer.Exit(code=1) from None
    if result.sampling_disabled_reason is not None:
        err_console.print(
            "[yellow]Review/response sampling is disabled without a token "
            "(set GITHUB_TOKEN).[/yellow]"
        )
    _print_summary(result, elapsed=time.perf_counter() - started, cache_enabled=not no_cache)


def _print_summary(result: FetchResult, *, elapsed: float, cache_enabled: bool) -> None:
    snapshot = result.snapshot
    info = snapshot.repo
    console.print(
        f"[bold]{info.full_name}[/bold]  "
        f"stars {info.stargazers_count:,} · forks {info.forks_count:,}"
    )
    console.print(f"Window: {snapshot.since:%Y-%m-%d} → {snapshot.fetched_at:%Y-%m-%d}")

    merged = sum(1 for pr in snapshot.pull_requests if pr.is_merged)
    table = Table(show_header=True, header_style="bold")
    table.add_column("Data")
    table.add_column("Count", justify="right")
    table.add_row("Commits", str(len(snapshot.commits)))
    table.add_row("Pull requests", f"{len(snapshot.pull_requests)} ({merged} merged)")
    table.add_row("Issues", str(len(snapshot.issues)))
    table.add_row("Contributors", str(len(snapshot.contributors)))
    table.add_row("Releases", str(len(snapshot.releases)))
    console.print(table)

    footer = f"Fetched in {elapsed:.2f}s · cache: {'on' if cache_enabled else 'off'}"
    limit = result.rate_limit
    if limit is not None:
        total = limit.limit if limit.limit is not None else "?"
        footer += f" · API rate limit: {limit.remaining}/{total}"
    console.print(f"[dim]{footer}[/dim]", highlight=False)
