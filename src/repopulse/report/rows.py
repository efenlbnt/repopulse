"""Report text shared by the terminal and HTML renderers: pure, no I/O, no styling.

Both reports show the same repository facts, metric rows and run summary; they are built
here once so the two outputs cannot drift apart. Renderers only decide how to *display*
these strings (Rich styles, HTML markup).
"""

from dataclasses import dataclass

from repopulse.formatting import DASH, format_hours
from repopulse.metrics.models import SampledDurationStats
from repopulse.report.models import AnalysisReport
from repopulse.report.sparkline import sparkline


@dataclass(frozen=True, slots=True)
class Row:
    """One metric row: ``label``, its headline ``value`` and a ``detail`` line."""

    label: str
    value: str
    detail: str
    sparkline: bool = False
    """``True`` when ``value`` is a sparkline (renderers may show it as a small chart)."""


@dataclass(frozen=True, slots=True)
class Section:
    """A titled group of metric rows (e.g. ``"Pull requests"``)."""

    title: str
    rows: tuple[Row, ...]


# --------------------------------------------------------------------------- helpers


def format_pct(value: float | None) -> str:
    """A ratio as a whole percentage (``0.42`` -> ``"42%"``); ``None`` is ``"—"``."""
    return DASH if value is None else f"{value:.0%}"


def plural(n: int, word: str) -> str:
    """``n`` with thousands separators and ``word``, pluralised with ``s`` unless ``n == 1``."""
    return f"{n:,} {word}" if n == 1 else f"{n:,} {word}s"


def join_parts(*parts: str | None) -> str:
    """Join the non-empty ``parts`` with ``" · "`` (``None`` and ``""`` are skipped)."""
    return " · ".join(p for p in parts if p)


def sampled_detail(stats: SampledDurationStats, verb: str, noun: str, sampling_on: bool) -> str:
    """Detail line of a sampled duration metric: its p90 and what the sample contained.

    E.g. ``"p90 2.0d · sample 100: 80 reviewed, 15 waiting, 5 closed without review"``;
    ``"sampling disabled"`` when no sample was fetched.
    """
    if not sampling_on:
        return "sampling disabled"
    p90 = f"p90 {format_hours(stats.p90_hours)}" if stats.p90_hours is not None else None
    sample = f"sample {stats.sample_size}: {stats.count} {verb}, {stats.pending} waiting"
    if stats.unanswered_closed:
        sample += f", {stats.unanswered_closed} closed without {noun}"
    return join_parts(p90, sample)


# --------------------------------------------------------------------------- report text


def repo_facts(report: AnalysisReport) -> str:
    """One line of repository facts: stars, forks, language, licence and default branch."""
    repo = report.repo
    return join_parts(
        f"★ {repo.stargazers_count:,} stars",
        f"{repo.forks_count:,} forks",
        repo.language,
        repo.license_spdx_id,
        f"branch {repo.default_branch}",
    )


def metric_sections(report: AnalysisReport) -> list[Section]:
    """The metric rows of the report, grouped by area; unmeasured values are ``"—"``."""
    m = report.metrics
    sampling_on = report.data.response_sample_size > 0
    activity = m.commit_activity
    weeks = activity.weeks
    bus = m.bus_factor
    new = m.new_contributors
    merge = m.pr_merge_time
    review = m.pr_review_wait
    ratio = m.issue_ratio
    response = m.issue_first_response
    rel = m.release_cadence
    return [
        Section(
            "Activity",
            (
                Row(
                    "Commits",
                    f"{activity.total:,}",
                    f"{activity.average_per_week:.1f}/week over {activity.window_weeks:.1f} weeks",
                ),
                Row(
                    "Weekly trend",
                    sparkline([w.commits for w in weeks]) or DASH,
                    join_parts(
                        f"{weeks[0].week_start:%b %d} → {weeks[-1].week_start:%b %d}",
                        f"peak {max(w.commits for w in weeks):,}/week",
                    )
                    if weeks
                    else "no weeks in window",
                    sparkline=True,
                ),
            ),
        ),
        Section(
            "People",
            (
                Row(
                    "Active contributors",
                    f"{m.active_contributors.count:,}",
                    "non-bot commit authors",
                ),
                Row(
                    "Bus factor",
                    f"{bus.value}",
                    " · ".join(f"{a.author} {a.share:.0%}" for a in bus.top_authors[:3])
                    or "no human commits",
                ),
                Row(
                    "New contributors",
                    format_pct(new.ratio),
                    f"{new.new} of {new.active} active are first-time",
                ),
            ),
        ),
        Section(
            "Pull requests",
            (
                Row(
                    "Time to merge",
                    format_hours(merge.median_hours),
                    join_parts(
                        f"p90 {format_hours(merge.p90_hours)}"
                        if merge.p90_hours is not None
                        else None,
                        f"{merge.count:,} merged",
                        f"{merge.pending:,} open",
                    ),
                ),
                Row(
                    "First review wait",
                    format_hours(review.median_hours),
                    sampled_detail(review, "reviewed", "review", sampling_on),
                ),
            ),
        ),
        Section(
            "Issues",
            (
                Row(
                    "Opened / closed",
                    f"{ratio.opened:,} / {ratio.closed:,}",
                    f"{ratio.still_open:,} still open · close rate {format_pct(ratio.close_rate)}",
                ),
                Row(
                    "First response",
                    format_hours(response.median_hours),
                    sampled_detail(response, "answered", "reply", sampling_on),
                ),
            ),
        ),
        Section(
            "Releases",
            (
                Row(
                    "Releases",
                    f"{rel.count:,}",
                    join_parts(
                        f"{rel.per_month:.2f}/month",
                        f"median {rel.median_days_between:.1f}d apart"
                        if rel.median_days_between is not None
                        else None,
                    ),
                ),
                Row(
                    "Latest",
                    rel.latest_tag or DASH,
                    f"published {rel.latest_published_at:%Y-%m-%d}"
                    if rel.latest_published_at
                    else "no release in window",
                ),
            ),
        ),
    ]


def run_summary(report: AnalysisReport) -> str:
    """Footer line about the run: fetch time, cache state and remaining API quota."""
    meta = report.meta
    if meta.rate_limit_remaining is not None:
        limit = f"/{meta.rate_limit_limit:,}" if meta.rate_limit_limit is not None else ""
        api = f"API {meta.rate_limit_remaining:,}{limit} left"
    else:
        api = "all responses cached"
    return join_parts(
        f"Fetched in {meta.elapsed_seconds:.1f}s" if meta.elapsed_seconds is not None else None,
        f"cache {'on' if meta.cache_enabled else 'off'}",
        api,
    )


def sampling_note(report: AnalysisReport) -> str | None:
    """Footer warning when response sampling was disabled, else ``None``."""
    reason = report.meta.sampling_disabled_reason
    return f"Note: response sampling disabled: {reason}" if reason else None
