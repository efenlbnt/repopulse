"""Tests for the report text shared by the terminal and HTML renderers."""

from datetime import timedelta
from typing import Any

import pytest

from repopulse.formatting import DASH
from repopulse.metrics.models import SampledDurationStats
from repopulse.models import Repo, RepoSnapshot
from repopulse.report import AnalysisReport, build_report
from repopulse.report.rows import (
    Row,
    format_pct,
    join_parts,
    metric_sections,
    plural,
    repo_facts,
    run_summary,
    sampled_detail,
    sampling_note,
)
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

SECTIONS = {
    "Activity": ["Commits", "Weekly trend"],
    "People": ["Active contributors", "Bus factor", "New contributors"],
    "Pull requests": ["Time to merge", "First review wait"],
    "Issues": ["Opened / closed", "First response"],
    "Releases": ["Releases", "Latest"],
}


def _repo(**update: Any) -> Repo:
    return Repo(
        full_name="acme/rocket",
        description=None,
        default_branch="main",
        stargazers_count=12345,
        forks_count=678,
        open_issues_count=1,
        created_at=dt(2020, 1, 1),
        pushed_at=UNTIL,
        archived=False,
        language="Python",
        license_spdx_id="MIT",
    ).model_copy(update=update)


def _full_report() -> AnalysisReport:
    authors = ["alice"] * 5 + ["bob"] * 3 + ["carol", "dave"]
    snapshot = RepoSnapshot(
        repo=_repo(),
        since=SINCE,
        fetched_at=UNTIL,
        commits=tuple(commit(a, SINCE + timedelta(days=2 + 7 * i)) for i, a in enumerate(authors)),
        pull_requests=(
            pr(1, dt(2026, 10, 1), merged=dt(2026, 10, 1) + 2 * H),
            pr(2, dt(2026, 10, 5), merged=dt(2026, 10, 5) + 50 * H),
            pr(3, dt(2026, 11, 20)),
        ),
        issues=(
            issue(10, dt(2026, 10, 2), closed=dt(2026, 10, 4)),
            issue(11, dt(2026, 11, 25)),
        ),
        contributors=(contributor("alice", 500), contributor("bob", 40)),
        releases=(release("v1.0.0", dt(2026, 9, 20)), release("v1.1.0", dt(2026, 11, 1))),
        pr_responses=(pr_response(1, dt(2026, 10, 1) + 0.5 * H), pr_response(3, None)),
        issue_responses=(issue_response(10, dt(2026, 10, 2) + 3 * H), issue_response(11, None)),
        response_sample_size=30,
    )
    return build_report(
        snapshot,
        tool_version="0.0.0",
        generated_at=UNTIL,
        cache_enabled=True,
        elapsed_seconds=1.5,
        rate_limit_remaining=4870,
        rate_limit_limit=5000,
    )


def _empty_report() -> AnalysisReport:
    """Nothing in the window and no response sample: every median is unmeasurable."""
    snapshot = RepoSnapshot(repo=_repo(), since=SINCE, fetched_at=UNTIL)
    return build_report(
        snapshot,
        tool_version="0.0.0",
        generated_at=UNTIL,
        cache_enabled=False,
        sampling_disabled_reason="no GITHUB_TOKEN",
    )


def _rows(report: AnalysisReport) -> dict[str, Row]:
    return {row.label: row for section in metric_sections(report) for row in section.rows}


def _with_meta(report: AnalysisReport, **update: Any) -> AnalysisReport:
    return report.model_copy(update={"meta": report.meta.model_copy(update=update)})


# --------------------------------------------------------------------------- helpers


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, "—"), (0.0, "0%"), (0.424, "42%"), (0.995, "100%"), (1.0, "100%")],
)
def test_format_pct(value: float | None, expected: str) -> None:
    assert format_pct(value) == expected


@pytest.mark.parametrize(
    ("n", "expected"), [(0, "0 days"), (1, "1 day"), (2, "2 days"), (1234, "1,234 days")]
)
def test_plural(n: int, expected: str) -> None:
    assert plural(n, "day") == expected


def test_join_parts_skips_none_and_empty_parts() -> None:
    assert join_parts("a", None, "", "b") == "a · b"
    assert join_parts(None, "") == ""


def _stats(*, p90: float | None = 48.0, unanswered: int = 0) -> SampledDurationStats:
    return SampledDurationStats(
        count=80,
        median_hours=5.0,
        p90_hours=p90,
        pending=15,
        sample_size=100,
        unanswered_closed=unanswered,
    )


@pytest.mark.parametrize(
    ("stats", "sampling_on", "expected"),
    [
        (_stats(), False, "sampling disabled"),
        (_stats(), True, "p90 2.0d · sample 100: 80 reviewed, 15 waiting"),
        (_stats(p90=None), True, "sample 100: 80 reviewed, 15 waiting"),
        (
            _stats(unanswered=5),
            True,
            "p90 2.0d · sample 100: 80 reviewed, 15 waiting, 5 closed without review",
        ),
    ],
)
def test_sampled_detail(stats: SampledDurationStats, sampling_on: bool, expected: str) -> None:
    assert sampled_detail(stats, "reviewed", "review", sampling_on) == expected


# --------------------------------------------------------------------------- report text


def test_metric_sections_have_every_area_and_row() -> None:
    sections = metric_sections(_full_report())
    assert {s.title: [row.label for row in s.rows] for s in sections} == SECTIONS
    assert list(SECTIONS) == [s.title for s in sections]
    assert [label for label, row in _rows(_full_report()).items() if row.sparkline] == [
        "Weekly trend"
    ]


def test_metric_sections_measured_values() -> None:
    rows = {label: (row.value, row.detail) for label, row in _rows(_full_report()).items()}
    assert rows == {
        "Commits": ("10", "0.8/week over 12.9 weeks"),
        "Weekly trend": ("██████████▁▁▁▁", "Aug 31 → Nov 30 · peak 1/week"),
        "Active contributors": ("4", "non-bot commit authors"),
        "Bus factor": ("1", "alice 50%"),
        "New contributors": ("0%", "0 of 4 active are first-time"),
        "Time to merge": ("1.1d", "p90 1.9d · 2 merged · 1 open"),
        "First review wait": ("30m", "p90 30m · sample 2: 1 reviewed, 1 waiting"),
        "Opened / closed": ("2 / 1", "1 still open · close rate 50%"),
        "First response": ("3.0h", "p90 3.0h · sample 2: 1 answered, 1 waiting"),
        "Releases": ("2", "0.68/month · median 42.0d apart"),
        "Latest": ("v1.1.0", "published 2026-11-01"),
    }


def test_metric_sections_unmeasurable_values_are_dash() -> None:
    rows = _rows(_empty_report())
    assert {label for label, row in rows.items() if row.value == DASH} == {
        "New contributors",
        "Time to merge",
        "First review wait",
        "First response",
        "Latest",
    }
    assert rows["Bus factor"].detail == "no human commits"
    assert rows["Time to merge"].detail == "0 merged · 0 open"
    assert rows["First review wait"].detail == "sampling disabled"
    assert rows["Opened / closed"].detail == f"0 still open · close rate {DASH}"
    assert rows["Releases"].detail == "0.00/month"
    assert rows["Latest"].detail == "no release in window"


def test_weekly_trend_without_weeks_is_dash() -> None:
    report = _empty_report()
    activity = report.metrics.commit_activity.model_copy(update={"weeks": ()})
    metrics = report.metrics.model_copy(update={"commit_activity": activity})
    trend = _rows(report.model_copy(update={"metrics": metrics}))["Weekly trend"]
    assert (trend.value, trend.detail) == (DASH, "no weeks in window")


def test_repo_facts_skip_missing_language_and_license() -> None:
    assert repo_facts(_full_report()) == "★ 12,345 stars · 678 forks · Python · MIT · branch main"
    report = _full_report().model_copy(update={"repo": _repo(language=None, license_spdx_id=None)})
    assert repo_facts(report) == "★ 12,345 stars · 678 forks · branch main"


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        ({}, "Fetched in 1.5s · cache on · API 4,870/5,000 left"),
        ({"rate_limit_limit": None}, "Fetched in 1.5s · cache on · API 4,870 left"),
        (
            {"rate_limit_remaining": None, "elapsed_seconds": None, "cache_enabled": False},
            "cache off · all responses cached",
        ),
    ],
)
def test_run_summary(meta: dict[str, Any], expected: str) -> None:
    assert run_summary(_with_meta(_full_report(), **meta)) == expected


def test_sampling_note() -> None:
    assert sampling_note(_full_report()) is None
    assert sampling_note(_empty_report()) == "Note: response sampling disabled: no GITHUB_TOKEN"
