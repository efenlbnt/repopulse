"""Tests for the chart distributions: PR merge time / open issue age histograms, authors."""

from datetime import timedelta

import pytest

from repopulse.metrics import (
    HistogramBucket,
    commit_author_distribution,
    compute_metrics,
    issue_ratio,
    open_issue_age_histogram,
    pr_merge_time,
    pr_merge_time_histogram,
)
from repopulse.models import Repo, RepoSnapshot
from tests.metrics_factories import commit, dt, issue, pr

SINCE = dt(2024, 1, 1)
UNTIL = dt(2024, 6, 1)
T0 = dt(2024, 2, 1)
ONE_S = timedelta(seconds=1)

PR_LABELS = ("<1h", "1-4h", "4-24h", "1-3d", "3-7d", "7-30d", "30d+")
ISSUE_LABELS = ("<1d", "1-7d", "7-30d", "30-90d", "90d+")


def _h(hours: float) -> timedelta:
    return timedelta(hours=hours)


def _counts(buckets: tuple[HistogramBucket, ...]) -> dict[str, int]:
    return {b.label: b.count for b in buckets}


# --- pr_merge_time_histogram ---------------------------------------------------------------


def test_pr_histogram_empty_has_every_bucket_at_zero() -> None:
    result = pr_merge_time_histogram([], SINCE, UNTIL)

    assert tuple(b.label for b in result) == PR_LABELS
    assert all(b.count == 0 for b in result)
    assert (result[0].lower_hours, result[0].upper_hours) == (0, 1)
    assert (result[-1].lower_hours, result[-1].upper_hours) == (720, None)


@pytest.mark.parametrize(
    ("hours", "label"),
    [
        (0, "<1h"),
        (1 - 1 / 3600, "<1h"),
        (1, "1-4h"),  # lower bound inclusive
        (4, "4-24h"),
        (24, "1-3d"),
        (72, "3-7d"),
        (168, "7-30d"),
        (720 - 1 / 3600, "7-30d"),
        (720, "30d+"),
        (5000, "30d+"),
    ],
)
def test_pr_histogram_bucket_boundaries(hours: float, label: str) -> None:
    result = pr_merge_time_histogram([pr(1, UNTIL - _h(hours), merged=UNTIL)], SINCE, UNTIL)

    assert {k: v for k, v in _counts(result).items() if v} == {label: 1}


def test_pr_histogram_uses_the_same_prs_as_pr_merge_time() -> None:
    prs = [
        pr(1, T0, merged=T0 + _h(2)),
        pr(2, T0, merged=T0 + _h(2), author=None),  # deleted account: kept
        pr(3, T0, merged=T0 + _h(2), author="dependabot[bot]", bot=True),  # bot: excluded
        pr(4, T0, closed=T0 + _h(2)),  # closed without merge
        pr(5, T0),  # still open -> pending, not merged
        pr(6, SINCE - _h(100), merged=SINCE - ONE_S),  # merged before the window
        pr(7, SINCE - _h(100), merged=SINCE),  # merged exactly at since: counted
        pr(8, T0, merged=UNTIL + ONE_S),  # merged after the window
    ]

    result = pr_merge_time_histogram(prs, SINCE, UNTIL)

    assert _counts(result) == {**dict.fromkeys(PR_LABELS, 0), "1-4h": 2, "3-7d": 1}
    assert sum(b.count for b in result) == pr_merge_time(prs, SINCE, UNTIL).count == 3


# --- open_issue_age_histogram --------------------------------------------------------------


def test_issue_age_histogram_empty_has_every_bucket_at_zero() -> None:
    result = open_issue_age_histogram([], SINCE, UNTIL)

    assert tuple(b.label for b in result) == ISSUE_LABELS
    assert all(b.count == 0 for b in result)


@pytest.mark.parametrize(
    ("age_hours", "label"),
    [
        (0, "<1d"),
        (24 - 1 / 3600, "<1d"),
        (24, "1-7d"),
        (168, "7-30d"),
        (720, "30-90d"),
        (2160 - 1 / 3600, "30-90d"),
        (2160, "90d+"),
    ],
)
def test_issue_age_bucket_boundaries(age_hours: float, label: str) -> None:
    result = open_issue_age_histogram([issue(1, UNTIL - _h(age_hours))], SINCE, UNTIL)

    assert {k: v for k, v in _counts(result).items() if v} == {label: 1}


def test_issue_age_counts_the_still_open_issues_of_issue_ratio() -> None:
    issues = [
        issue(1, UNTIL - _h(2)),
        issue(2, UNTIL - _h(48), author="github-actions[bot]", bot=True),  # bot: excluded
        issue(3, UNTIL - _h(48), closed=UNTIL - _h(1)),  # closed
        issue(4, SINCE - ONE_S),  # opened before the window: not counted
        issue(5, SINCE),  # opened exactly at since: counted (age = window length)
        issue(6, UNTIL + ONE_S),  # opened after the window
        issue(7, UNTIL - _h(200), author=None),  # deleted account: kept
    ]

    result = open_issue_age_histogram(issues, SINCE, UNTIL)

    assert _counts(result) == {**dict.fromkeys(ISSUE_LABELS, 0), "<1d": 1, "7-30d": 1, "90d+": 1}
    assert sum(b.count for b in result) == issue_ratio(issues, SINCE, UNTIL).still_open == 3


# --- commit_author_distribution ------------------------------------------------------------


def test_author_distribution_empty() -> None:
    result = commit_author_distribution([])

    assert result.top == ()
    assert (result.other_authors, result.other_commits, result.total_commits) == (0, 0, 0)


def test_author_distribution_excludes_bots_and_ranks_authors() -> None:
    commits = [
        commit("bob"),
        commit("alice"),
        commit("bob"),
        commit("dependabot[bot]", bot=True),
        commit(None, email="Anon@Example.com"),
    ]

    result = commit_author_distribution(commits)

    assert [(a.author, a.commits, a.share) for a in result.top] == [
        ("bob", 2, 0.5),
        ("alice", 1, 0.25),
        ("anon@example.com", 1, 0.25),  # ties alphabetically; e-mail lower-cased
    ]
    assert (result.other_authors, result.other_commits, result.total_commits) == (0, 0, 4)


def test_author_distribution_groups_authors_beyond_the_top_ten_as_others() -> None:
    # u00 has 13 commits, u01 12, ... u12 1 -> 13 authors, 91 commits.
    commits = [commit(f"u{i:02}") for i in range(13) for _ in range(13 - i)]

    result = commit_author_distribution(commits)

    assert [a.author for a in result.top] == [f"u{i:02}" for i in range(10)]
    assert result.top[0].share == pytest.approx(13 / 91)
    assert (result.other_authors, result.other_commits, result.total_commits) == (3, 6, 91)
    assert sum(a.commits for a in result.top) + result.other_commits == result.total_commits


# --- engine wiring -------------------------------------------------------------------------


REPO = Repo(
    full_name="octo/hello",
    description=None,
    default_branch="main",
    stargazers_count=0,
    forks_count=0,
    open_issues_count=0,
    created_at=dt(2020, 1, 1),
    pushed_at=None,
    archived=False,
    language=None,
    license_spdx_id=None,
)


def test_compute_metrics_fills_distributions_from_the_window() -> None:
    snapshot = RepoSnapshot(
        repo=REPO,
        since=SINCE,
        fetched_at=UNTIL,
        commits=(commit("alice", T0), commit("bob", SINCE - ONE_S)),  # bob outside window
        pull_requests=(pr(1, T0, merged=T0 + _h(30)),),
        issues=(issue(1, UNTIL - _h(30)),),
    )

    d = compute_metrics(snapshot).distributions

    assert _counts(d.pr_merge_time)["1-3d"] == 1
    assert _counts(d.open_issue_age)["1-7d"] == 1
    assert [a.author for a in d.commit_authors.top] == ["alice"]
    assert d.commit_authors.total_commits == 1


def test_compute_metrics_issue_age_total_equals_still_open_with_bot_issues() -> None:
    # 2 human + 2 bot issues opened in the window and still open, plus a closed bot issue:
    # both the histogram and issue_ratio drop the bots -> 2 == 2 (bots would make it 4).
    snapshot = RepoSnapshot(
        repo=REPO,
        since=SINCE,
        fetched_at=UNTIL,
        issues=(
            issue(1, UNTIL - _h(30)),
            issue(2, T0, author=None),
            issue(3, UNTIL - _h(30), author="dependabot[bot]", bot=True),
            issue(4, T0, author="renovate", bot=True),
            issue(5, T0, closed=T0 + _h(1), author="stale[bot]", bot=True),
        ),
    )

    m = compute_metrics(snapshot)

    assert sum(b.count for b in m.distributions.open_issue_age) == m.issue_ratio.still_open == 2
    assert (m.issue_ratio.opened, m.issue_ratio.closed) == (2, 0)
