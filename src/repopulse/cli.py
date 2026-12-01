"""Command-line interface for RepoPulse."""

import asyncio
import io
import re
import webbrowser
from collections.abc import Callable, Coroutine
from contextlib import ExitStack
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.markup import escape

from repopulse import __version__
from repopulse.config import Settings, get_settings
from repopulse.formatting import format_size
from repopulse.github import AuthenticationError, GitHubError, RateLimited
from repopulse.progress import ProgressCallback
from repopulse.report import AnalysisReport, ComparisonReport
from repopulse.report.html import render_html
from repopulse.report.terminal import FetchProgress, render_comparison, render_report
from repopulse.service import analyze_repositories, analyze_repository

app = typer.Typer(
    name="repopulse",
    help="Measure the pulse of any GitHub repository.",
    no_args_is_help=True,
    add_completion=False,
)
cache_app = typer.Typer(
    name="cache",
    help="Manage the local GitHub response cache.",
    no_args_is_help=True,
)
app.add_typer(cache_app)

console = Console()
err_console = Console(stderr=True)

NEW_PAT_URL = "https://github.com/settings/personal-access-tokens/new"
_CREATE_TOKEN = (
    f"Create a token at {NEW_PAT_URL} (read-only access to public repositories is enough)"
)

_REPO_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
_RELATIVE_SINCE = re.compile(r"^(\d+)([dw])$")
_DATE_SINCE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class OutputFormat(StrEnum):
    """Output formats of ``analyze``."""

    TABLE = "table"
    JSON = "json"
    HTML = "html"


class CompareFormat(StrEnum):
    """Output formats of ``compare`` (no HTML report for comparisons yet)."""

    TABLE = "table"
    JSON = "json"


STDOUT = Path("-")
"""``--output -`` writes the report to stdout instead of a file."""

MAX_SINCE_DAYS = 36_500
"""Upper bound for relative ``--since`` values (100 years; GitHub is younger than that)."""


def parse_since(value: str, *, today: date) -> int | datetime:
    """Parse a ``--since`` value.

    ``90d`` / ``12w`` return a number of days (the client anchors it to "now");
    ``YYYY-MM-DD`` returns midnight UTC of that date, which must be before ``today``.
    Raises :class:`ValueError` with a user-facing message for anything else.
    """
    text = value.strip().lower()
    if match := _RELATIVE_SINCE.fullmatch(text):
        amount, unit = int(match[1]), match[2]
        days = amount * 7 if unit == "w" else amount
        if days < 1:
            msg = f"{value!r} is an empty window; use at least 1d"
            raise ValueError(msg)
        if days > MAX_SINCE_DAYS:
            msg = f"{value!r} is too long; use at most {MAX_SINCE_DAYS}d"
            raise ValueError(msg)
        return days
    if _DATE_SINCE.fullmatch(text):
        try:
            start = date.fromisoformat(text)
        except ValueError:
            msg = f"{value!r} is not a valid date"
            raise ValueError(msg) from None
        if start >= today:
            msg = f"{value!r} must be before today ({today.isoformat()}, UTC)"
            raise ValueError(msg)
        return datetime(start.year, start.month, start.day, tzinfo=UTC)
    msg = f"expected e.g. '90d', '12w' or 'YYYY-MM-DD', got {value!r}"
    raise ValueError(msg)


def _since_kwargs(value: str | None) -> dict[str, Any]:
    """Turn ``--since`` into ``since`` / ``since_days`` service arguments."""
    if value is None:
        return {}
    try:
        parsed = parse_since(value, today=datetime.now(UTC).date())
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="'--since'") from None
    return {"since": parsed} if isinstance(parsed, datetime) else {"since_days": parsed}


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"repopulse {__version__}")
        raise typer.Exit()


def _validate_repo(value: str) -> str:
    if not _REPO_PATTERN.fullmatch(value) or value.split("/")[1] in {".", ".."}:
        raise typer.BadParameter(f"expected format 'owner/repo', got {value!r}")
    return value


def _validate_repos(values: list[str]) -> list[str]:
    if len(values) != 2:
        raise typer.BadParameter(f"expected exactly two repositories, got {len(values)}")
    return [_validate_repo(value) for value in values]


def _split(repo: str) -> tuple[str, str]:
    owner, name = repo.split("/")
    return owner, name


def _warn(message: str) -> None:
    err_console.print(f"[yellow]{escape(message)}[/yellow]", highlight=False, soft_wrap=True)


def _warn_missing_token(settings: Settings) -> None:
    if settings.github_token is None:
        _warn(
            "GITHUB_TOKEN is not set: unauthenticated requests are limited to 60 per hour. "
            f"{_CREATE_TOKEN} and set GITHUB_TOKEN."
        )


def _on_rate_limit_wait(seconds: float, reason: str) -> None:
    _warn(f"{reason}; waiting {seconds:.0f}s before retrying...")


def _error_message(exc: GitHubError, settings: Settings) -> str:
    if isinstance(exc, AuthenticationError):
        return (
            "GitHub rejected GITHUB_TOKEN (invalid or expired). "
            f"Create a new token at {NEW_PAT_URL} - read-only access to public "
            "repositories is enough."
        )
    if isinstance(exc, RateLimited) and settings.github_token is None:
        return f"{exc.message} {_CREATE_TOKEN}."
    return exc.message


def _fail(message: str) -> NoReturn:
    """Print ``message`` as an error on stderr and exit with code 1 (no traceback)."""
    err_console.print(f"[red]Error:[/red] {escape(message)}", highlight=False, soft_wrap=True)
    raise typer.Exit(code=1)


def _load_settings() -> Settings:
    """Load settings, turning an invalid configuration into a friendly error (exit 1)."""
    try:
        return get_settings()
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'settings'}: {error['msg']}"
            for error in exc.errors()
        )
        _fail(f"invalid configuration (check REPOPULSE_* environment variables / .env): {problems}")


def _run[T](coro: Coroutine[Any, Any, T], settings: Settings) -> T:
    """Run ``coro``; GitHub failures become a red stderr message and exit code 1."""
    try:
        return asyncio.run(coro)
    except GitHubError as exc:
        _fail(_error_message(exc, settings))


def _emit(
    output: Path | None,
    fmt: OutputFormat,
    json_text: Callable[[], str],
    render: Callable[[Console], None],
) -> None:
    """Write the result to stdout or ``output`` (JSON as-is, tables as plain text)."""
    if fmt is OutputFormat.JSON:
        text = json_text() + "\n"
    elif output is None:
        render(console)
        return
    else:
        recorder = Console(record=True, width=120, file=io.StringIO(), color_system=None)
        render(recorder)
        text = recorder.export_text()
    if output is None:
        typer.echo(text, nl=False)
        return
    _write(output, text)


def _write(output: Path, text: str) -> None:
    """Write ``text`` to stdout (``-``) or to ``output`` and confirm on stderr.

    File write failures exit with code 1.
    """
    if output == STDOUT:
        typer.echo(text, nl=False)
        return
    try:
        output.write_text(text, encoding="utf-8")
        size = output.stat().st_size
    except OSError as exc:
        _fail(f"cannot write {output}: {exc.strerror or exc}")
    err_console.print(
        f"Report written to {escape(str(output))} ({format_size(size)})",
        highlight=False,
        soft_wrap=True,
    )


SinceOption = Annotated[
    str | None,
    typer.Option(
        "--since",
        metavar="90d|12w|YYYY-MM-DD",
        help=(
            "Start of the analysis window: days ('90d'), weeks ('12w') or a date "
            "(UTC midnight). Default: REPOPULSE_DEFAULT_SINCE_DAYS, i.e. 90d."
        ),
        show_default=False,
    ),
]
FormatOption = Annotated[
    OutputFormat,
    typer.Option(
        "--format",
        "-f",
        help=(
            "Output format: 'table' (terminal), 'json' or 'html' (a self-contained, offline "
            "report written to --output, default ./OWNER-REPO-report.html)."
        ),
        case_sensitive=False,
    ),
]
CompareFormatOption = Annotated[
    CompareFormat,
    typer.Option(
        "--format",
        "-f",
        help="Output format.",
        case_sensitive=False,
    ),
]
NoCacheOption = Annotated[
    bool,
    typer.Option("--no-cache", help="Bypass the local response cache."),
]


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
    since: SinceOption = None,
    fmt: FormatOption = OutputFormat.TABLE,
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            dir_okay=False,
            allow_dash=True,
            help=(
                "Write the report to FILE (tables as plain text); '-' means stdout. "
                "HTML defaults to ./OWNER-REPO-report.html."
            ),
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
    no_cache: NoCacheOption = False,
    open_browser: Annotated[
        bool,
        typer.Option("--open", help="Open the HTML report in the default browser."),
    ] = False,
    no_ai: Annotated[
        bool,
        typer.Option(
            "--no-ai",
            help="Skip the AI summary (written only when ANTHROPIC_API_KEY is set).",
        ),
    ] = False,
) -> None:
    """Analyze a GitHub repository and report its health metrics."""
    if open_browser and fmt is not OutputFormat.HTML:
        raise typer.BadParameter("requires --format html", param_hint="'--open'")
    if open_browser and output == STDOUT:
        raise typer.BadParameter("cannot open a report written to stdout", param_hint="'--open'")
    window = _since_kwargs(since)
    settings = _load_settings()
    owner, name = _split(repo)
    _warn_missing_token(settings)
    if settings.github_token is None and sample_size:
        _warn(
            f"--sample-size {sample_size} without a token needs up to "
            f"{2 * sample_size} extra requests and will likely hit the rate limit."
        )

    def run(
        on_progress: ProgressCallback | None = None,
        on_ai_start: Callable[[], None] | None = None,
    ) -> AnalysisReport:
        return _run(
            analyze_repository(
                owner,
                name,
                settings=settings,
                use_cache=not no_cache,
                response_sample_size=sample_size,
                on_rate_limit_wait=_on_rate_limit_wait,
                on_progress=on_progress,
                no_ai=no_ai,
                on_ai_start=on_ai_start,
                on_ai_error=lambda reason: _warn(f"AI summary skipped: {reason}"),
                **window,
            ),
            settings,
        )

    if fmt is not OutputFormat.JSON and err_console.is_terminal:
        with ExitStack() as live:
            progress = live.enter_context(FetchProgress(err_console, repo))

            def show_ai_status() -> None:
                # Rich shows one live display at a time: swap the fetch progress for a spinner.
                live.close()
                live.enter_context(err_console.status("Writing AI summary..."))

            report = run(progress.callback, show_ai_status)
    else:
        report = run()
    if report.meta.sampling_disabled_reason is not None:
        _warn("Review/response sampling is disabled without a token (set GITHUB_TOKEN).")
    if fmt is OutputFormat.HTML:
        path = output or Path(f"{owner}-{name}-report.html")
        _write(path, render_html(report))
        if open_browser:
            try:
                opened = webbrowser.open(path.resolve().as_uri())
            except webbrowser.Error:
                opened = False
            if not opened:
                _warn(f"Could not open a browser; open {path} manually.")
        return
    _emit(
        output,
        fmt,
        lambda: report.model_dump_json(indent=2),
        lambda target: render_report(target, report),
    )


@app.command()
def compare(
    repos: Annotated[
        list[str],
        typer.Argument(
            metavar="OWNER/REPO OWNER/REPO",
            help="The two repositories to compare.",
            callback=_validate_repos,
            show_default=False,
        ),
    ],
    since: SinceOption = None,
    fmt: CompareFormatOption = CompareFormat.TABLE,
    no_cache: NoCacheOption = False,
) -> None:
    """Analyze two GitHub repositories side by side."""
    window = _since_kwargs(since)
    settings = _load_settings()
    _warn_missing_token(settings)
    coro = analyze_repositories(
        [_split(repo) for repo in repos],
        settings=settings,
        use_cache=not no_cache,
        on_rate_limit_wait=_on_rate_limit_wait,
        **window,
    )
    if fmt is CompareFormat.TABLE and err_console.is_terminal:
        with err_console.status(f"Fetching {' and '.join(repos)}..."):
            reports = _run(coro, settings)
    else:
        reports = _run(coro, settings)
    if any(r.meta.sampling_disabled_reason is not None for r in reports):
        _warn("Review/response sampling is disabled without a token (set GITHUB_TOKEN).")
    _emit(
        None,
        OutputFormat(fmt),
        lambda: ComparisonReport(reports=reports).model_dump_json(indent=2),
        lambda target: render_comparison(target, reports),
    )


@cache_app.command("path")
def cache_path() -> None:
    """Print the location of the response cache file."""
    typer.echo(str(_load_settings().cache_path))


@cache_app.command("clear")
def cache_clear() -> None:
    """Delete the response cache (the next run fetches everything from GitHub again)."""
    path = _load_settings().cache_path
    files = (Path(f"{path}{suffix}") for suffix in ("", "-wal", "-shm"))
    existing = [file for file in files if file.exists()]
    if not existing:
        console.print(
            f"No cache at {escape(str(path))}; nothing to clear.", highlight=False, soft_wrap=True
        )
        return
    freed = 0
    try:
        for file in existing:
            freed += file.stat().st_size
            file.unlink()
    except OSError as exc:
        _fail(f"cannot delete {path}: {exc.strerror or exc}")
    console.print(
        f"Cleared the response cache at {escape(str(path))} ({freed / 1024:.1f} KiB freed).",
        highlight=False,
        soft_wrap=True,
    )
