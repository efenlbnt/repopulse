"""Tests for the Rich terminal rendering (plain-text assertions; snapshots live elsewhere)."""

import io
from datetime import timedelta

import pytest
from rich.console import Console

from repopulse.models import Repo, RepoSnapshot
from repopulse.progress import STAGES, ProgressEvent
from repopulse.report import (
    AnalysisReport,
    FetchProgress,
    build_report,
    render_comparison,
    render_report,
    sparkline,
)
from repopulse.report.terminal import _best
from tests.metrics_factories import (
    commit,
    contributor,
    dt,
    issue,
    issue_response,
    pr,
    pr_response,
    release,
)

SINCE = dt(2026, 9, 2)
UNTIL = dt(2026, 12, 1)
H = timedelta(hours=1)


def _repo(name: str = "octo/hello", *, archived: bool = False) -> Repo:
    return Repo(
        full_name=name,
        description="A friendly test repository",
        default_branch="main",
        stargazers_count=12345,
        forks_count=678,
        open_issues_count=3,
        created_at=dt(2020, 1, 1),
        pushed_at=UNTIL,
        archived=archived,
        language="Python",
        license_spdx_id="MIT",
    )


def _snapshot(name: str = "octo/hello", *, archived: bool = False) -> RepoSnapshot:
    authors = ["alice"] * 6 + ["bob"] * 3 + ["carol"]
    commits = (
        *(commit(a, SINCE + timedelta(days=3 + 8 * i)) for i, a in enumerate(authors)),
        commit("dependabot[bot]", SINCE + timedelta(days=5), bot=True),
    )
    prs = (
        pr(1, dt(2026, 10, 1), merged=dt(2026, 10, 1) + 0.5 * H),
        pr(2, dt(2026, 10, 5), merged=dt(2026, 10, 5) + 5.6 * H),
        pr(3, dt(2026, 10, 9), merged=dt(2026, 10, 9) + 77 * H),
        pr(4, dt(2026, 11, 20)),
    )
    issues = (
        issue(10, dt(2026, 10, 2), closed=dt(2026, 10, 4)),
        issue(11, dt(2026, 10, 12), closed=dt(2026, 10, 20)),
        issue(12, dt(2026, 11, 25)),
    )
    return RepoSnapshot(
        repo=_repo(name, archived=archived),
        since=SINCE,
        fetched_at=UNTIL,
        commits=commits,
        pull_requests=prs,
        issues=issues,
        contributors=(contributor("alice", 500), contributor("bob", 40), contributor("carol", 1)),
        releases=(release("v1.0.0", dt(2026, 9, 20)), release("v1.1.0", dt(2026, 11, 1))),
        pr_responses=(
            pr_response(1, dt(2026, 10, 1) + 0.25 * H),
            pr_response(2, dt(2026, 10, 5) + 0.75 * H),
            pr_response(4, None),
        ),
        issue_responses=(
            issue_response(10, dt(2026, 10, 2) + 3 * H),
            issue_response(11, None),
            issue_response(12, None),
        ),
        response_sample_size=30,
    )


def _report(
    name: str = "octo/hello",
    *,
    archived: bool = False,
    snapshot: RepoSnapshot | None = None,
    sampling_disabled_reason: str | None = None,
    rate_limit: tuple[int, int] | None = (4870, 5000),
) -> AnalysisReport:
    return build_report(
        snapshot or _snapshot(name, archived=archived),
        tool_version="0.1.0",
        generated_at=UNTIL,
        cache_enabled=True,
        elapsed_seconds=1.23,
        sampling_disabled_reason=sampling_disabled_reason,
        rate_limit_remaining=rate_limit[0] if rate_limit else None,
        rate_limit_limit=rate_limit[1] if rate_limit else None,
    )


def _render(report: AnalysisReport, width: int = 100) -> str:
    console = Console(record=True, width=width, color_system=None)
    render_report(console, report)
    return console.export_text()


# --------------------------------------------------------------------------- sparkline


def test_sparkline_empty() -> None:
    assert sparkline([]) == ""


def test_sparkline_single_and_equal_values_use_middle_block() -> None:
    assert sparkline([5]) == "▄"
    assert sparkline([3, 3, 3]) == "▄▄▄"


def test_sparkline_increasing_spans_full_range() -> None:
    assert sparkline(range(8)) == "▁▂▃▄▅▆▇█"
    assert sparkline([0, 10]) == "▁█"


def test_sparkline_scales_negative_values() -> None:
    assert sparkline([-5, 0, 5]) == "▁▅█"


# --------------------------------------------------------------------------- render_report


def test_render_report_contains_key_sections() -> None:
    report = _report()
    text = _render(report, width=140)  # wide enough that no detail cell wraps

    assert "octo/hello" in text
    assert "A friendly test repository" in text
    assert "★ 12,345 stars" in text
    assert "678 forks" in text
    assert "Python" in text and "MIT" in text
    assert "2026-09-02 → 2026-12-01 (90 days)" in text
    assert f"{report.health.score}/100" in text
    assert f"Grade {report.health.grade}" in text
    for component in report.health.components:
        assert component.label in text
    # merge 0.5h / 5.6h / 77h -> median 5.6h, p90 2.6d; review 15m / 45m -> median 30m
    assert "5.6h" in text
    assert "p90 2.6d" in text
    assert "30m" in text
    assert "sample 3: 2 reviewed, 1 waiting" in text
    assert "sample 3: 1 answered, 1 waiting, 1 closed without reply" in text
    assert "alice 60%" in text
    assert "v1.1.0" in text
    assert "Fetched in 1.2s · cache on · API 4,870/5,000 left" in text
    assert "repopulse 0.1.0" in text
    assert "Archived" not in text
    assert "sampling disabled" not in text


def test_render_report_sparkline_matches_weekly_commits() -> None:
    report = _report()
    expected = sparkline([w.commits for w in report.metrics.commit_activity.weeks])
    assert expected
    assert expected in _render(report)


def test_render_report_archived_warning() -> None:
    assert "Archived: this repository is read-only" in _render(_report(archived=True))


def test_render_report_unmeasurable_components_and_sampling_note() -> None:
    empty = RepoSnapshot(repo=_repo(), since=SINCE, fetched_at=UNTIL)
    report = _report(snapshot=empty, sampling_disabled_reason="rate limit too low", rate_limit=None)
    assert report.health.coverage < 1
    text = _render(report)

    unmeasured = [c for c in report.health.components if c.score is None]
    assert unmeasured
    for component in unmeasured:
        line = next(line for line in text.splitlines() if component.label in line)
        assert "—" in line
    assert "Score based on" in text
    assert "sampling disabled" in text
    assert "Note: response sampling disabled: rate limit too low" in text
    assert "all responses cached" in text
    assert "no human commits" in text
    assert "no release in window" in text


@pytest.mark.parametrize("width", [80, 120])
def test_render_report_fits_width(width: int) -> None:
    text = _render(_report(), width=width)
    assert all(len(line) <= width for line in text.splitlines())
    assert "Health" in text


# --------------------------------------------------------------------------- comparison


def test_render_comparison_two_reports_highlights_best() -> None:
    strong = _report("octo/strong")
    weak = _report(
        "octo/weak", snapshot=RepoSnapshot(repo=_repo("octo/weak"), since=SINCE, fetched_at=UNTIL)
    )
    console = Console(record=True, width=100, color_system=None)
    render_comparison(console, [strong, weak])
    text = console.export_text()

    assert "octo/strong" in text and "octo/weak" in text
    assert f"{strong.health.score} ({strong.health.grade})" in text
    assert "Health score" in text and "Issue first response" in text
    assert "—" in text

    styled = Console(record=True, width=100, force_terminal=True, color_system="standard")
    render_comparison(styled, [strong, weak])
    assert "\x1b[1;32m" in styled.export_text(styles=True)


def test_render_comparison_fits_80_columns_with_three_reports() -> None:
    console = Console(record=True, width=80, color_system=None)
    render_comparison(console, [_report("a/one"), _report("b/two"), _report("c/three")])
    assert all(len(line) <= 80 for line in console.export_text().splitlines())


def test_best_value_per_direction() -> None:
    assert _best([1.0, 3.0, None], higher_is_better=True) == 3.0
    assert _best([1.0, 3.0], higher_is_better=False) == 1.0
    assert _best([2.0, 2.0], higher_is_better=True) is None
    assert _best([2.0, None], higher_is_better=True) is None
    assert _best([1.0, 3.0], higher_is_better=None) is None  # e.g. stars: shown, not ranked


def test_render_comparison_does_not_highlight_stars() -> None:
    popular = _report("octo/popular")
    other = _report(
        "octo/other",
        snapshot=_snapshot("octo/other").model_copy(
            update={"repo": _repo("octo/other").model_copy(update={"stargazers_count": 1})}
        ),
    )
    console = Console(record=True, width=100, force_terminal=True, color_system="standard")
    render_comparison(console, [popular, other])
    stars = next(line for line in console.export_text(styles=True).splitlines() if "Stars" in line)
    assert "12,345" in stars
    assert "\x1b[1;32m" not in stars


# --------------------------------------------------------------------------- progress


def _events() -> list[ProgressEvent]:
    return [
        ProgressEvent("repo", 1, done=True, total=1),
        ProgressEvent("commits", 100),
        ProgressEvent("commits", 250, done=True),
        ProgressEvent("reviews", 3, total=10),
        ProgressEvent("reviews", 10, done=True, total=10),
        ProgressEvent("comments", 4, done=True, total=10),
        *(
            ProgressEvent(s, 0, done=True)
            for s in STAGES
            if s not in {"repo", "commits", "reviews", "comments"}
        ),
    ]


def test_fetch_progress_is_silent_without_terminal() -> None:
    console = Console(record=True, width=100, color_system=None)
    with FetchProgress(console, "Fetching octo/hello") as progress:
        for event in _events():
            progress.callback(event)
    assert console.export_text() == ""


def test_fetch_progress_renders_stages_on_terminal() -> None:
    console = Console(record=True, width=100, force_terminal=True, color_system=None)
    with FetchProgress(console, "Fetching octo/hello") as progress:
        assert progress.callback is not None
        progress.callback(ProgressEvent("commits", 100))
        console.print("waiting for rate limit")
        for event in _events():
            progress.callback(event)
    text = console.export_text()

    assert "Fetching octo/hello" in text
    assert "waiting for rate limit" in text
    assert "Commits" in text and "250" in text
    assert "PR reviews (sample)" in text and "10/10" in text
    # done before reaching its total: shows the count only, still finished
    assert "Issue comments (sample)" in text and "4/10" not in text
    assert "✓" in text


def test_fetch_progress_is_transient() -> None:
    out = io.StringIO()
    console = Console(file=out, width=100, force_terminal=True, color_system=None)
    with FetchProgress(console, "Fetching octo/hello") as progress:
        progress.callback(ProgressEvent("repo", 1, done=True, total=1))
    raw = out.getvalue()
    tail = raw[raw.rindex("Repository") :]
    # after the final frame (label + 1 stage line) both lines are erased again
    assert tail.count("\x1b[1A\x1b[2K") == 2


def test_fetch_progress_hides_stages_without_events() -> None:
    console = Console(record=True, width=100, force_terminal=True, color_system=None)
    with FetchProgress(console, "Fetching") as progress:
        progress.callback(ProgressEvent("repo", 1, done=True, total=1))
    text = console.export_text()
    assert "Repository" in text
    assert "Pull requests" not in text
