"""Single-file, offline HTML rendering of :class:`~repopulse.report.models.AnalysisReport`.

:func:`render_html` fills the Jinja2 template ``templates/report.html.j2`` and inlines the
vendored ``plotly-basic`` bundle, so the page needs no network access. Chart data is built
here as plain Plotly figure dicts (no Python ``plotly`` dependency) and embedded with
``tojson``; the page script applies the light/dark theme colours (CSS variables) and draws
them with ``Plotly.react``. The theme follows the system setting unless the header button
overrides it (system → light → dark, kept in ``localStorage["repopulse-theme"]``). The
output depends only on the report, so it is deterministic.
"""

from functools import cache
from html import escape
from importlib.resources import files
from typing import Any

from jinja2 import Environment, PackageLoader, StrictUndefined

from repopulse.formatting import DASH, format_hours
from repopulse.metrics.contributors import BUS_FACTOR_THRESHOLD
from repopulse.metrics.health import grade_for
from repopulse.metrics.models import DurationStats, HistogramBucket
from repopulse.report.models import AnalysisReport
from repopulse.report.rows import (
    format_pct,
    metric_sections,
    plural,
    repo_facts,
    run_summary,
    sampling_note,
)

_LABEL_MAX = 20
"""Contributor names longer than this are shortened on the axis (full name on hover)."""
_MARKER_ROW = 18
"""Height in px of one row of histogram marker labels (above the plot area)."""

Figure = dict[str, Any]


@cache
def _environment() -> Environment:
    return Environment(
        loader=PackageLoader("repopulse.report", "templates"),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


@cache
def _plotly_js() -> str:
    resource = files("repopulse.report").joinpath("vendor/plotly-basic.min.js")
    return resource.read_text(encoding="utf-8")


_BAR_TEXT = {"--c-dim": "--fg", "--muted": "--card"}
"""Text colour inside author bars, by bar colour (default white)."""


def render_html(report: AnalysisReport) -> str:
    """Render ``report`` as a self-contained HTML page (inline CSS, JS and chart data)."""
    template = _environment().get_template("report.html.j2")
    return template.render(
        report=report,
        repo_facts=repo_facts(report),
        window=f"{report.window.since:%Y-%m-%d} → {report.window.until:%Y-%m-%d} "
        f"({plural(round(report.window.days), 'day')})",
        components=[
            (c, None if c.score is None else grade_for(round(c.score)))
            for c in report.health.components
        ],
        charts=_charts(report),
        sections=metric_sections(report),
        footer=run_summary(report),
        sampling_note=sampling_note(report),
        dash=DASH,
        plotly_js=_plotly_js(),
    )


# --------------------------------------------------------------------------- charts


def _chart(
    chart_id: str, title: str, note: str, empty: str | None, figure: Figure, summary: str
) -> dict[str, Any]:
    """One chart card; ``empty`` (a message) replaces the figure when there is no data.

    ``summary`` is the text alternative of the chart (its ``aria-label``).
    """
    return {
        "id": chart_id,
        "title": title,
        "note": note,
        "empty": empty,
        "figure": figure,
        "summary": summary,
    }


def _charts(report: AnalysisReport) -> list[dict[str, Any]]:
    m = report.metrics
    d = m.distributions
    return [
        _commit_chart(report),
        _author_chart(report),
        _histogram_chart(
            "chart-pr-merge",
            "Time to merge",
            f"{m.pr_merge_time.count:,} merged pull requests (non-bot), "
            f"median {format_hours(m.pr_merge_time.median_hours)}",
            "No pull requests merged in the window.",
            d.pr_merge_time,
            "PRs",
            "Pull requests",
            "--c-prs",
            m.pr_merge_time,
        ),
        _histogram_chart(
            "chart-issue-age",
            "Open issue age",
            f"{m.issue_ratio.still_open:,} non-bot issues opened in the window and still open, "
            "by age at the end of the window (ages are capped at the window length)",
            "No issues opened in the window are still open.",
            d.open_issue_age,
            "issues",
            "Issues",
            "--c-issues",
        ),
    ]


def _commit_chart(report: AnalysisReport) -> dict[str, Any]:
    activity = report.metrics.commit_activity
    figure: Figure = {
        "color": "--c-commits",
        "data": [
            {
                "type": "scatter",
                "mode": "lines+markers",
                "x": [w.week_start.isoformat() for w in activity.weeks],
                "y": [w.commits for w in activity.weeks],
                "fill": "tozeroy",
                "fillcolor": "--c-commits-fill",
                "hovertemplate": "Week of %{x|%b %d, %Y}<br>%{y} commits<extra></extra>",
            }
        ],
        "layout": {
            "xaxis": {"type": "date"},
            "yaxis": {"title": {"text": "Commits"}, "rangemode": "tozero"},
        },
    }
    peak = max(activity.weeks, key=lambda w: w.commits, default=None)
    return _chart(
        "chart-commits",
        "Commit activity",
        f"{activity.total:,} commits in the window, per ISO week "
        f"({activity.average_per_week:.1f}/week on average)",
        None if activity.total else "No commits in the window.",
        figure,
        f"Commits per week: {plural(activity.total, 'commit')} over "
        f"{plural(len(activity.weeks), 'week')}"
        + (f", peak {peak.commits:,} in the week of {peak.week_start:%b %d, %Y}" if peak else ""),
    )


def _short(name: str) -> str:
    return name if len(name) <= _LABEL_MAX else name[: _LABEL_MAX - 1] + "…"


def _author_chart(report: AnalysisReport) -> dict[str, Any]:
    """Commits per author; the bus factor authors are highlighted, the rest are dimmed.

    Highlighting goes by name (an author is highlighted when listed in
    ``bus_factor.top_authors``), not by position, so it stays correct even if the two
    rankings ever differed. Both use the same ranking today, so the highlighted bars are
    the first ``min(bus_factor.value, len(top))`` ones. "Others" is never highlighted.
    """
    dist = report.metrics.distributions.commit_authors
    bus = report.metrics.bus_factor
    bus_authors = {a.author for a in bus.top_authors}
    rows = [
        (a.author, a.commits, a.share, "--c-authors" if a.author in bus_authors else "--c-dim")
        for a in dist.top
    ]
    highlighted = sum(a.author in bus_authors for a in dist.top)
    if dist.other_commits:
        rows.append(
            (
                f"Others ({dist.other_authors:,} authors)",
                dist.other_commits,
                dist.other_commits / dist.total_commits,
                "--muted",
            )
        )
    # Plotly treats ``<...>`` in labels as markup; HTML-escaped text is displayed verbatim.
    positions = list(range(len(rows)))
    figure: Figure = {
        "data": [
            {
                "type": "bar",
                "orientation": "h",
                "x": [n for _, n, _, _ in rows],
                "y": positions,
                "text": [f"{share:.0%}" for _, _, share, _ in rows],
                "textposition": "auto",
                "customdata": [escape(name) for name, _, _, _ in rows],
                "marker": {"color": [color for _, _, _, color in rows]},
                # White text on the strong bars, body text on the light dimmed ones and card
                # colour on "Others" (white on its light grey would be unreadable in dark mode).
                "insidetextfont": {
                    "color": [_BAR_TEXT.get(color, "#ffffff") for *_, color in rows]
                },
                "hovertemplate": "%{customdata}<br>%{x} commits (%{text})<extra></extra>",
            }
        ],
        "layout": {
            "height": 60 + 26 * len(rows),
            "xaxis": {"title": {"text": "Commits"}, "rangemode": "tozero"},
            "yaxis": {
                "autorange": "reversed",
                "tickvals": positions,
                "ticktext": [escape(_short(name)) for name, _, _, _ in rows],
                "showgrid": False,
            },
        },
    }
    pct = format_pct(BUS_FACTOR_THRESHOLD)
    if not bus.value:
        bus_note = None
    elif highlighted == bus.value:
        bus_note = (
            f"Highlighted: {plural(highlighted, 'author')} who made at least {pct} "
            f"of the commits (bus factor {bus.value})"
        )
    else:  # more bus factor authors than bars: every listed author is highlighted
        bus_note = (
            f"Bus factor {bus.value}: it takes {plural(bus.value, 'author')} to reach {pct} "
            f"of the commits; all {highlighted} listed here are highlighted"
        )
    note = f"Share of {dist.total_commits:,} non-bot commits in the window"
    return _chart(
        "chart-authors",
        "Contributors",
        f"{note}. {bus_note}" if bus_note else note,
        None if dist.total_commits else "No human commits in the window.",
        figure,
        "Commits per author: "
        + ", ".join(f"{name} {n:,} ({share:.0%})" for name, n, share, _ in rows)
        + f"; bus factor {bus.value}",
    )


def _histogram_chart(
    chart_id: str,
    title: str,
    note: str,
    empty: str,
    buckets: tuple[HistogramBucket, ...],
    noun: str,
    axis_title: str,
    color: str,
    stats: DurationStats | None = None,
) -> dict[str, Any]:
    """A pre-bucketed histogram; with ``stats``, its median and p90 are marked on it."""
    layout: Figure = {
        "xaxis": {"type": "category"},
        "yaxis": {"title": {"text": axis_title}, "rangemode": "tozero"},
    }
    values = () if stats is None else (("median", stats.median_hours), ("p90", stats.p90_hours))
    markers = [(name, hours) for name, hours in values if hours is not None]
    if markers:
        middle = (len(buckets) - 1) / 2
        positions = [_bucket_position(buckets, hours) for _, hours in markers]
        layout["shapes"] = [
            {
                "type": "line",
                "xref": "x",
                "yref": "paper",
                "x0": x,
                "x1": x,
                "y0": 0,
                "y1": 1,
                "line": {
                    "color": "--fg",
                    "width": 1.5,
                    "dash": "dash" if name == "median" else "dot",
                },
            }
            for (name, _), x in zip(markers, positions, strict=True)
        ]
        # Labels sit above the plot, one row per marker, so they never overlap (also when
        # both markers fall in the same bucket); they point inwards from the chart edges.
        layout["annotations"] = [
            {
                "xref": "x",
                "yref": "paper",
                "x": x,
                "y": 1,
                "yanchor": "bottom",
                "yshift": 2 + _MARKER_ROW * row,
                "xanchor": "left" if x <= middle else "right",
                "showarrow": False,
                "text": f"{name} {format_hours(hours)}",
                "font": {"color": "--fg", "size": 11},
            }
            for row, ((name, hours), x) in enumerate(zip(markers, positions, strict=True))
        ]
        layout["margin"] = {"t": 8 + _MARKER_ROW * len(markers)}
    figure: Figure = {
        "color": color,
        "data": [
            {
                "type": "bar",
                "x": [b.label for b in buckets],
                "y": [b.count for b in buckets],
                "hovertemplate": f"%{{x}}: %{{y}} {noun}<extra></extra>",
            }
        ],
        "layout": layout,
    }
    has_data = any(b.count for b in buckets)
    counts = ", ".join(f"{b.label} {b.count:,}" for b in buckets)
    marked = "".join(f"; {name} {format_hours(hours)}" for name, hours in markers)
    return _chart(
        chart_id,
        title,
        note,
        None if has_data else empty,
        figure,
        f"Histogram of {title.lower()}, {noun} per bucket: {counts}{marked}",
    )


def _bucket_position(buckets: tuple[HistogramBucket, ...], hours: float) -> float:
    """x position of ``hours`` on a categorical histogram axis (bucket ``i`` is centred on ``i``).

    Bucket ``i`` covers ``[i - 0.5, i + 0.5)`` on the axis. The value is placed in the
    bucket that contains it (``lower <= hours < upper``, as when counting) by linear
    interpolation inside that bucket::

        x = i - 0.5 + (hours - lower) / (upper - lower)

    The open-ended last bucket (``upper is None``) has no width to interpolate over, so
    its values are placed at its centre, ``x = i``.
    """
    index = next(i for i, b in enumerate(buckets) if b.upper_hours is None or hours < b.upper_hours)
    bucket = buckets[index]
    if bucket.upper_hours is None:
        return float(index)
    return index - 0.5 + (hours - bucket.lower_hours) / (bucket.upper_hours - bucket.lower_hours)
