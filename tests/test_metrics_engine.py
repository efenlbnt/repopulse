"""Tests that compute_metrics wires each metric to the right snapshot data."""

from datetime import UTC, datetime, timedelta

from repopulse.metrics import (
    RepoMetrics,
    bus_factor,
    compute_metrics,
    weekly_commit_activity,
)
from repopulse.models import (
    Commit,
    Contributor,
    Issue,
    IssueResponse,
    PullRequest,
    PullRequestResponse,
    Release,
    Repo,
    RepoSnapshot,
    User,
)

SINCE = datetime(2024, 1, 1, tzinfo=UTC)  # a Monday
UNTIL = datetime(2024, 1, 29, tzinfo=UTC)  # 28 days later, also a Monday
REPO = Repo(
    full_name="octo/hello",
    description=None,
    default_branch="main",
    stargazers_count=0,
    forks_count=0,
    open_issues_count=0,
    created_at=datetime(2020, 1, 1, tzinfo=UTC),
    pushed_at=None,
    archived=False,
    language=None,
    license_spdx_id=None,
)


def _commit(sha: str, login: str | None, at: datetime, user_type: str = "User") -> Commit:
    return Commit(
        sha=sha,
        author=User(login=login, type=user_type) if login else None,
        author_name=login or "anon",
        author_email=f"{login or 'Anon'}@example.com",
        authored_at=at,
        committed_at=at,
        message="msg",
    )


def _snapshot() -> RepoSnapshot:
    d = timedelta(days=1)
    commits = (
        _commit("1", "alice", SINCE + d),
        _commit("2", "alice", SINCE + 8 * d),
        _commit("3", "bob", SINCE + 9 * d),
        _commit("4", "dependabot[bot]", SINCE + 9 * d, "Bot"),
        _commit("5", None, SINCE + 10 * d),
        _commit("6", "carol", SINCE - 5 * d),  # before the window
    )
    prs = (
        PullRequest(
            number=1,
            title="merged",
            author=None,
            state="closed",
            draft=False,
            created_at=SINCE,
            closed_at=SINCE + d,
            merged_at=SINCE + d,
        ),
        PullRequest(
            number=2,
            title="open",
            author=None,
            state="open",
            draft=False,
            created_at=SINCE + 2 * d,
            closed_at=None,
            merged_at=None,
        ),
        PullRequest(
            number=3,
            title="bump deps",
            author=User(login="dependabot[bot]", type="Bot"),  # excluded everywhere
            state="closed",
            draft=False,
            created_at=SINCE + 2 * d,
            closed_at=SINCE + 2 * d + timedelta(hours=1),
            merged_at=SINCE + 2 * d + timedelta(hours=1),
        ),
        PullRequest(
            number=4,
            title="abandoned",
            author=User(login="erin", type="User"),
            state="closed",
            draft=False,
            created_at=SINCE + 3 * d,
            closed_at=SINCE + 4 * d,
            merged_at=None,
        ),
    )
    issues = (
        Issue(
            number=10,
            title="bug",
            author=None,
            state="closed",
            created_at=SINCE + d,
            closed_at=SINCE + 3 * d,
            comments=1,
            labels=(),
        ),
        Issue(
            number=11,
            title="automated report",
            author=User(login="github-actions[bot]", type="Bot"),  # excluded
            state="open",
            created_at=SINCE + d,
            closed_at=None,
            comments=0,
            labels=(),
        ),
    )
    return RepoSnapshot(
        repo=REPO,
        since=SINCE,
        fetched_at=UNTIL,
        commits=commits,
        pull_requests=prs,
        issues=issues,
        contributors=(
            Contributor(login="alice", type="User", contributions=50),
            Contributor(login="bob", type="User", contributions=1),
        ),
        releases=(
            Release(
                tag_name="v1",
                name=None,
                published_at=SINCE + 3 * d,
                prerelease=False,
                draft=False,
            ),
        ),
        pr_responses=(
            PullRequestResponse(number=1, first_review_at=SINCE + timedelta(hours=2)),
            PullRequestResponse(number=2, first_review_at=None),
            PullRequestResponse(number=3, first_review_at=None),
            PullRequestResponse(number=4, first_review_at=None),
        ),
        issue_responses=(
            IssueResponse(number=10, first_response_at=SINCE + d + timedelta(hours=3)),
            IssueResponse(number=11, first_response_at=None),
        ),
        response_sample_size=4,
    )


def test_compute_metrics_wires_every_metric() -> None:
    m = compute_metrics(_snapshot())

    assert isinstance(m, RepoMetrics)
    assert (m.repo, m.since, m.until, m.window_days) == ("octo/hello", SINCE, UNTIL, 28.0)
    assert m.commit_activity.total == 5  # bot included, carol's pre-window commit excluded
    assert len(m.commit_activity.weeks) == 5
    assert m.active_contributors.logins == ("alice", "anon@example.com", "bob")
    assert m.bus_factor.value == 1  # 4 human window commits, alice has 2 = 50%
    assert m.pr_merge_time.count == 1
    assert m.pr_merge_time.median_hours == 24.0
    assert m.pr_merge_time.pending == 1
    review = m.pr_review_wait
    # #1 reviewed, #2 open -> pending, #4 closed unreviewed -> unanswered_closed, #3 bot.
    assert (review.count, review.pending, review.unanswered_closed, review.sample_size) == (
        1,
        1,
        1,
        3,
    )
    assert review.median_hours == 2.0
    first = m.issue_first_response
    assert (first.count, first.pending, first.unanswered_closed, first.sample_size) == (1, 0, 0, 1)
    assert first.median_hours == 3.0
    # issue_ratio skips bots too: only #10 counts (#11 is github-actions[bot]).
    assert (m.issue_ratio.opened, m.issue_ratio.closed, m.issue_ratio.close_rate) == (1, 1, 1.0)
    assert m.issue_ratio.still_open == 0
    assert m.release_cadence.latest_tag == "v1"
    assert (m.new_contributors.new, m.new_contributors.active) == (1, 2)
    assert m.new_contributors.logins == ("bob",)


def test_compute_metrics_uses_window_commits_for_bus_factor() -> None:
    snapshot = _snapshot()
    m = compute_metrics(snapshot)
    in_window = [c for c in snapshot.commits if SINCE <= c.authored_at <= UNTIL]
    assert m.bus_factor == bus_factor(in_window)
    assert m.commit_activity == weekly_commit_activity(snapshot.commits, SINCE, UNTIL)


def test_compute_metrics_on_empty_snapshot() -> None:
    m = compute_metrics(RepoSnapshot(repo=REPO, since=SINCE, fetched_at=UNTIL))
    assert m.commit_activity.total == 0
    assert m.active_contributors.count == 0
    assert m.bus_factor.value == 0
    assert m.pr_merge_time.median_hours is None
    assert m.pr_review_wait.sample_size == 0
    assert m.issue_ratio.close_rate is None
    assert m.release_cadence.count == 0
    assert m.new_contributors.ratio is None
