"""Rich terminal rendering of :class:`~repopulse.report.models.AnalysisReport`.

Three entry points, all of which only *print* to the given :class:`~rich.console.Console`:

* :func:`render_report` - header, health score gauge with its components, grouped metric
  tables and a run footer for one repository.
* :func:`render_comparison` - one table comparing several reports side by side, with the
  better value of each row highlighted.
* :class:`FetchProgress` - per-stage spinners / counters while a snapshot is fetched; a
  no-op when the console is not a terminal (pipes, tests).
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Self

from rich import box
from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.progress import BarColumn, Progress, ProgressColumn, SpinnerColumn, Task, TextColumn
from rich.table import Table
from rich.text import Text

from repopulse.formatting import DASH, format_hours
from repopulse.metrics.health import Grade, grade_for
from repopulse.metrics.models import SampledDurationStats
from repopulse.progress import STAGES, ProgressCallback, ProgressEvent, Stage
from repopulse.report.models import AnalysisReport
from repopulse.report.sparkline import sparkline

GRADE_STYLES: dict[Grade, str] = {
    "A": "bold green",
    "B": "bold green",
    "C": "bold yellow",
    "D": "bold red",
    "F": "bold red",
}
BEST_STYLE = "bold green"
_GAUGE_WIDTH = 30
_COMPONENT_BAR_WIDTH = 10


# --------------------------------------------------------------------------- formatting


def _pct(value: float | None) -> str:
    return DASH if value is None else f"{value:.0%}"


def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}" if n == 1 else f"{n:,} {word}s"


def _bar(score: float, width: int) -> str:
    filled = round(score / 100 * width)
    return "█" * filled + "░" * (width - filled)


def _score_style(score: float) -> str:
    return GRADE_STYLES[grade_for(round(score))]


def _join(*parts: str | None) -> str:
    return " · ".join(p for p in parts if p)


# --------------------------------------------------------------------------- report


def render_report(console: Console, report: AnalysisReport) -> None:
    """Print the full single-repository report to ``console``."""
    console.print(_header(report))
    console.print(_health(report))
    console.print(_metrics(report))
    console.print(_footer(report))


def _header(report: AnalysisReport) -> Panel:
    repo = report.repo
    window = report.window
    lines: list[RenderableType] = []
    if repo.description:
        lines.append(Text(repo.description, style="italic"))
    facts = _join(
        f"★ {repo.stargazers_count:,} stars",
        f"{repo.forks_count:,} forks",
        repo.language,
        repo.license_spdx_id,
        f"branch {repo.default_branch}",
    )
    lines.append(Text(facts))
    days = round(window.days)
    lines.append(
        Text.assemble(
            ("Window ", "dim"),
            f"{window.since:%Y-%m-%d} → {window.until:%Y-%m-%d} ",
            (f"({_plural(days, 'day')})", "dim"),
        )
    )
    if repo.archived:
        lines.append(Text("⚠ Archived: this repository is read-only", style="bold yellow"))
    return Panel(
        Group(*lines),
        title=Text(repo.full_name, style="bold cyan"),
        title_align="left",
        box=box.ROUNDED,
        border_style="cyan",
    )


def _health(report: AnalysisReport) -> Panel:
    health = report.health
    style = GRADE_STYLES[health.grade]
    gauge = Text.assemble(
        (f"{health.score}", style),
        ("/100  ", "dim"),
        (f"Grade {health.grade}", style),
        "   ",
        (_bar(health.score, _GAUGE_WIDTH), style),
    )

    table = Table(box=box.SIMPLE_HEAD, show_edge=False, expand=True, padding=(0, 1), pad_edge=False)
    table.add_column("Component", no_wrap=True)
    table.add_column("", no_wrap=True)
    table.add_column("Score", justify="right", no_wrap=True)
    table.add_column("Weight", justify="right", no_wrap=True)
    table.add_column("Detail", overflow="fold", ratio=1)
    for comp in health.components:
        weight = f"{comp.weight:g}"
        if comp.score is None:
            table.add_row(
                comp.label,
                Text("·" * _COMPONENT_BAR_WIDTH, style="dim"),
                DASH,
                weight,
                comp.detail,
                style="dim",
            )
        else:
            comp_style = _score_style(comp.score)
            table.add_row(
                comp.label,
                Text(_bar(comp.score, _COMPONENT_BAR_WIDTH), style=comp_style),
                Text(f"{comp.score:.0f}", style=comp_style),
                weight,
                comp.detail,
            )

    parts: list[RenderableType] = [gauge, Text(), table]
    if health.coverage < 1:
        parts.append(
            Text(
                f"Score based on {health.coverage:.0%} of the total weight; "
                f"components marked {DASH} had no data in the window.",
                style="dim",
            )
        )
    return Panel(Group(*parts), title="Health", title_align="left", box=box.ROUNDED)


def _sampled_detail(stats: SampledDurationStats, verb: str, noun: str, sampling_on: bool) -> str:
    if not sampling_on:
        return "sampling disabled"
    p90 = f"p90 {format_hours(stats.p90_hours)}" if stats.p90_hours is not None else None
    sample = f"sample {stats.sample_size}: {stats.count} {verb}, {stats.pending} waiting"
    if stats.unanswered_closed:
        sample += f", {stats.unanswered_closed} closed without {noun}"
    return _join(p90, sample)


def _metrics(report: AnalysisReport) -> Panel:
    m = report.metrics
    sampling_on = report.data.response_sample_size > 0

    table = Table(box=box.SIMPLE_HEAD, show_edge=False, expand=True, padding=(0, 1), pad_edge=False)
    table.add_column("Metric", no_wrap=True)
    table.add_column("Value", justify="right", no_wrap=True)
    table.add_column("Details", overflow="fold", ratio=1)

    def section(area: str, rows: Iterable[tuple[str, str | Text, str]]) -> None:
        if table.row_count:
            table.add_row()
        table.add_row(Text(area, style="bold cyan"))
        for metric, value, details in rows:
            table.add_row(f"  {metric}", value, Text(details, style="dim"))

    # Activity
    activity = m.commit_activity
    weeks = activity.weeks
    trend_detail = (
        _join(
            f"{weeks[0].week_start:%b %d} → {weeks[-1].week_start:%b %d}",
            f"peak {max(w.commits for w in weeks):,}/week",
        )
        if weeks
        else "no weeks in window"
    )
    section(
        "Activity",
        [
            (
                "Commits",
                f"{activity.total:,}",
                f"{activity.average_per_week:.1f}/week over {activity.window_weeks:.1f} weeks",
            ),
            (
                "Weekly trend",
                Text(sparkline([w.commits for w in weeks]) or DASH, style="green"),
                trend_detail,
            ),
        ],
    )

    # People
    bus = m.bus_factor
    new = m.new_contributors
    top = " · ".join(f"{a.author} {a.share:.0%}" for a in bus.top_authors[:3])
    section(
        "People",
        [
            ("Active contributors", f"{m.active_contributors.count:,}", "non-bot commit authors"),
            ("Bus factor", f"{bus.value}", top or "no human commits"),
            (
                "New contributors",
                _pct(new.ratio),
                f"{new.new} of {new.active} active are first-time",
            ),
        ],
    )

    # Pull requests
    merge = m.pr_merge_time
    review = m.pr_review_wait
    section(
        "Pull requests",
        [
            (
                "Time to merge",
                format_hours(merge.median_hours),
                _join(
                    f"p90 {format_hours(merge.p90_hours)}" if merge.p90_hours is not None else None,
                    f"{merge.count:,} merged",
                    f"{merge.pending:,} open",
                ),
            ),
            (
                "First review wait",
                format_hours(review.median_hours),
                _sampled_detail(review, "reviewed", "review", sampling_on),
            ),
        ],
    )

    # Issues
    ratio = m.issue_ratio
    response = m.issue_first_response
    section(
        "Issues",
        [
            (
                "Opened / closed",
                f"{ratio.opened:,} / {ratio.closed:,}",
                f"{ratio.still_open:,} still open · close rate {_pct(ratio.close_rate)}",
            ),
            (
                "First response",
                format_hours(response.median_hours),
                _sampled_detail(response, "answered", "reply", sampling_on),
            ),
        ],
    )

    # Releases
    rel = m.release_cadence
    latest_date = (
        f"published {rel.latest_published_at:%Y-%m-%d}" if rel.latest_published_at else None
    )
    between = (
        f"median {rel.median_days_between:.1f}d apart"
        if rel.median_days_between is not None
        else None
    )
    section(
        "Releases",
        [
            (
                "Releases",
                f"{rel.count:,}",
                _join(f"{rel.per_month:.2f}/month", between),
            ),
            ("Latest", rel.latest_tag or DASH, latest_date or "no release in window"),
        ],
    )
    return Panel(table, title="Metrics", title_align="left", box=box.ROUNDED)


def _footer(report: AnalysisReport) -> Group:
    meta = report.meta
    if meta.rate_limit_remaining is not None:
        limit = f"/{meta.rate_limit_limit:,}" if meta.rate_limit_limit is not None else ""
        api = f"API {meta.rate_limit_remaining:,}{limit} left"
    else:
        api = "all responses cached"
    line = _join(
        f"Fetched in {meta.elapsed_seconds:.1f}s" if meta.elapsed_seconds is not None else None,
        f"cache {'on' if meta.cache_enabled else 'off'}",
        api,
        f"generated {meta.generated_at:%Y-%m-%d %H:%M} UTC",
        f"repopulse {meta.tool_version}",
    )
    parts: list[RenderableType] = [Text(line, style="dim")]
    if meta.sampling_disabled_reason:
        parts.append(
            Text(f"Note: response sampling disabled: {meta.sampling_disabled_reason}", "yellow")
        )
    return Group(*parts)


# --------------------------------------------------------------------------- comparison


@dataclass(frozen=True, slots=True)
class _Row:
    label: str
    cell: Callable[[AnalysisReport], tuple[str, float | None]]
    """Returns ``(display text, comparable value or None)``."""
    higher_is_better: bool | None
    """``None``: shown but never highlighted (no agreed "better" direction)."""


def _hours_cell(hours: float | None) -> tuple[str, float | None]:
    return format_hours(hours), hours


_COMPARISON_ROWS: tuple[_Row, ...] = (
    _Row("Health score", lambda r: (f"{r.health.score} ({r.health.grade})", r.health.score), True),
    _Row(
        "Stars",
        lambda r: (f"{r.repo.stargazers_count:,}", r.repo.stargazers_count),
        None,
    ),
    _Row(
        "Commits / week",
        lambda r: (
            f"{r.metrics.commit_activity.average_per_week:.1f}",
            r.metrics.commit_activity.average_per_week,
        ),
        True,
    ),
    _Row(
        "Active contributors",
        lambda r: (
            f"{r.metrics.active_contributors.count:,}",
            r.metrics.active_contributors.count,
        ),
        True,
    ),
    _Row(
        "Bus factor",
        lambda r: (f"{r.metrics.bus_factor.value}", r.metrics.bus_factor.value),
        True,
    ),
    _Row(
        "New contributors",
        lambda r: (_pct(r.metrics.new_contributors.ratio), r.metrics.new_contributors.ratio),
        True,
    ),
    _Row("PR time to merge", lambda r: _hours_cell(r.metrics.pr_merge_time.median_hours), False),
    _Row(
        "PR first review wait",
        lambda r: _hours_cell(r.metrics.pr_review_wait.median_hours),
        False,
    ),
    _Row(
        "Issue first response",
        lambda r: _hours_cell(r.metrics.issue_first_response.median_hours),
        False,
    ),
    _Row(
        "Issue close rate",
        lambda r: (_pct(r.metrics.issue_ratio.close_rate), r.metrics.issue_ratio.close_rate),
        True,
    ),
    _Row(
        "Releases / month",
        lambda r: (
            f"{r.metrics.release_cadence.per_month:.2f}",
            r.metrics.release_cadence.per_month,
        ),
        True,
    ),
)


def _best(values: Sequence[float | None], higher_is_better: bool | None) -> float | None:
    """The winning value of a row, or ``None`` when there is nothing to compare."""
    known = [v for v in values if v is not None]
    if higher_is_better is None or len(known) < 2 or min(known) == max(known):
        return None
    return max(known) if higher_is_better else min(known)


def render_comparison(console: Console, reports: Sequence[AnalysisReport]) -> None:
    """Print one table comparing ``reports`` (one column each), best value per row in green.

    "Better" is defined per row: higher for score, activity, people, close rate and release
    cadence; lower for the median durations. Stars are shown but never highlighted. Rows
    where fewer than two repositories have a value, or all values tie, are not highlighted.
    """
    table = Table(
        title="Repository comparison",
        title_justify="left",
        title_style="bold",
        caption=f"green = better · {DASH} = no data",
        caption_justify="left",
        caption_style="dim",
        box=box.SIMPLE_HEAD,
        padding=(0, 1),
    )
    table.add_column("Metric", no_wrap=True)
    for report in reports:
        header = Text.assemble(
            (report.repo.full_name, "bold cyan"),
            "\n",
            (f"{report.window.days:.0f} days", "dim"),
        )
        table.add_column(header, justify="right", overflow="fold")

    for row in _COMPARISON_ROWS:
        cells = [row.cell(report) for report in reports]
        best = _best([value for _, value in cells], row.higher_is_better)
        table.add_row(
            row.label,
            *(
                Text(text, style=BEST_STYLE if best is not None and value == best else "")
                for text, value in cells
            ),
        )
    console.print(table)


# --------------------------------------------------------------------------- progress

_STAGE_LABELS: dict[Stage, str] = {
    "repo": "Repository",
    "commits": "Commits",
    "pull_requests": "Pull requests",
    "issues": "Issues",
    "contributors": "Contributors",
    "releases": "Releases",
    "reviews": "PR reviews (sample)",
    "comments": "Issue comments (sample)",
}


class _OptionalBarColumn(ProgressColumn):
    """A bar only for tasks whose total is known up front."""

    def __init__(self, bar_width: int) -> None:
        super().__init__()
        self._bar = BarColumn(bar_width=bar_width)

    def render(self, task: Task) -> RenderableType:
        if not task.fields.get("has_total"):
            return Text("")
        return self._bar.render(task)


class _CountColumn(ProgressColumn):
    """``"1,234"`` or ``"12/30"`` when the total is known."""

    def render(self, task: Task) -> Text:
        done = int(task.completed)
        if task.fields.get("has_total") and task.total is not None:
            return Text(f"{done:,}/{int(task.total):,}", style="cyan")
        return Text(f"{done:,}", style="cyan")


class _LabelledProgress(Progress):
    def __init__(self, label: str, console: Console) -> None:
        self._label = Text(label, style="bold")  # read by get_renderables during init
        super().__init__(
            SpinnerColumn(finished_text=Text("✓", style="bold green")),
            TextColumn("{task.description}"),
            _CountColumn(),
            _OptionalBarColumn(bar_width=20),
            console=console,
            transient=True,
        )

    def get_renderables(self) -> Iterable[RenderableType]:
        yield self._label
        yield from super().get_renderables()


class FetchProgress:
    """Live per-stage progress for a snapshot fetch, driven by :class:`ProgressEvent`.

    Use as a context manager and pass :attr:`callback` to the client. Each stage gets a
    line (spinner + item count, plus a bar when the total is known) the first time it
    reports, and a green ✓ once it is done; the whole block is cleared when the context
    exits (transient), leaving only the report on screen. When ``console`` is not a
    terminal everything is a no-op, so pipes and captured output stay clean. Other output
    printed through the same console while the progress is live (e.g. rate-limit waits) is
    shown above it.
    """

    def __init__(self, console: Console, label: str) -> None:
        self._enabled = console.is_terminal
        self._progress = _LabelledProgress(label, console)
        self._tasks = {
            stage: self._progress.add_task(_STAGE_LABELS[stage], total=None, visible=False)
            for stage in STAGES
        }

    @property
    def callback(self) -> ProgressCallback:
        """The :data:`~repopulse.progress.ProgressCallback` to hand to the fetcher."""
        return self._on_event

    def _on_event(self, event: ProgressEvent) -> None:
        if not self._enabled:
            return
        task_id = self._tasks[event.stage]
        total = event.total
        if event.done and (total is None or event.count < total):
            total = event.count  # finishes the task so the spinner turns into a ✓
        has_total = event.total is not None and total == event.total
        self._progress.update(
            task_id,
            completed=event.count,
            total=total,
            visible=True,
            has_total=has_total,
        )

    def __enter__(self) -> Self:
        if self._enabled:
            self._progress.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._enabled:
            self._progress.stop()
