"""Tests for the 0-100 repository health score."""

from datetime import date, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from repopulse.metrics import (
    ActiveContributors,
    BusFactor,
    CommitAuthorDistribution,
    Distributions,
    DurationStats,
    HealthComponent,
    HealthScore,
    HealthWeights,
    IssueRatio,
    NewContributors,
    ReleaseCadence,
    RepoMetrics,
    SampledDurationStats,
    WeekBucket,
    WeeklyActivity,
    compute_metrics,
    health_score,
)
from repopulse.metrics.health import grade_for, interpolate
from repopulse.models import Repo, RepoSnapshot
from tests.metrics_factories import commit, dt, issue, issue_response, pr, release

SINCE = dt(2024, 1, 1)
UNTIL = dt(2024, 1, 29)


def activity(per_week: float, weeks: int = 4) -> WeeklyActivity:
    buckets = tuple(
        WeekBucket(week_start=date(2024, 1, 1) + timedelta(weeks=i), commits=0)
        for i in range(weeks)
    )
    return WeeklyActivity(
        weeks=buckets,
        total=round(per_week * weeks),
        window_weeks=float(weeks),
        average_per_week=per_week,
    )


def durations(median: float | None, count: int = 10, pending: int = 0) -> DurationStats:
    return DurationStats(count=count, median_hours=median, p90_hours=median, pending=pending)


def sampled(median: float | None, count: int = 10, pending: int = 0) -> SampledDurationStats:
    return SampledDurationStats(
        count=count,
        median_hours=median,
        p90_hours=median,
        pending=pending,
        sample_size=count + pending,
    )


def perfect(**update: Any) -> RepoMetrics:
    """Metrics that score 100 on every component, with ``update`` applied."""
    base = RepoMetrics(
        repo="octo/hello",
        since=SINCE,
        until=UNTIL,
        window_days=28.0,
        commit_activity=activity(10),
        active_contributors=ActiveContributors(count=10, logins=tuple(f"u{i}" for i in range(10))),
        bus_factor=BusFactor(value=5, total_commits=40, top_authors=()),
        pr_merge_time=durations(24),
        pr_review_wait=sampled(24),
        issue_first_response=sampled(24),
        issue_ratio=IssueRatio(opened=10, closed=10, still_open=0, close_rate=1.0),
        release_cadence=ReleaseCadence(
            count=1,
            per_month=1.0,
            median_days_between=None,
            latest_tag="v1.0.0",
            latest_published_at=dt(2024, 1, 15),
        ),
        new_contributors=NewContributors(new=0, active=10, ratio=0.0, logins=()),
        distributions=Distributions(
            pr_merge_time=(),
            open_issue_age=(),
            commit_authors=CommitAuthorDistribution(
                top=(), other_authors=0, other_commits=0, total_commits=0
            ),
        ),
    )
    return base.model_copy(update=update)


def component(result: HealthScore, key: str) -> HealthComponent:
    return next(c for c in result.components if c.key == key)


# --- piecewise-linear mapping per component ---------------------------------------------


@pytest.mark.parametrize(
    ("per_week", "expected"),
    [(0, 0), (1, 30), (2, 60), (6, 80), (10, 100), (25, 100)],
)
def test_activity_curve(per_week: float, expected: float) -> None:
    result = health_score(perfect(commit_activity=activity(per_week)))
    assert component(result, "activity").score == pytest.approx(expected)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, 0), (1, 20), (2, 50), (3, 75), (4, 87.5), (5, 100), (9, 100)],
)
def test_bus_factor_curve(value: int, expected: float) -> None:
    bus = BusFactor(value=value, total_commits=10 if value else 0, top_authors=())
    result = health_score(perfect(bus_factor=bus))
    assert component(result, "bus_factor").score == pytest.approx(expected)


@pytest.mark.parametrize(
    ("count", "expected"), [(0, 0), (1, 20), (4, 20 + 3 * 80 / 9), (10, 100), (50, 100)]
)
def test_contributors_curve(count: int, expected: float) -> None:
    contributors = ActiveContributors(count=count, logins=tuple(f"u{i}" for i in range(count)))
    result = health_score(perfect(active_contributors=contributors))
    assert component(result, "contributors").score == pytest.approx(expected)


@pytest.mark.parametrize(
    ("hours", "expected"),
    [(0.5, 100), (24, 100), (96, 80), (168, 60), (444, 30), (720, 0), (5000, 0)],
)
def test_pr_merge_time_curve(hours: float, expected: float) -> None:
    result = health_score(perfect(pr_merge_time=durations(hours)))
    assert component(result, "pr_merge_time").score == pytest.approx(expected)


@pytest.mark.parametrize(
    ("hours", "expected"), [(1, 100), (24, 100), (180, 50), (336, 0), (1000, 0)]
)
@pytest.mark.parametrize("key", ["pr_review_wait", "issue_first_response"])
def test_wait_curves(key: str, hours: float, expected: float) -> None:
    result = health_score(perfect(**{key: sampled(hours)}))
    assert component(result, key).score == pytest.approx(expected)


@pytest.mark.parametrize(
    ("closed", "opened", "expected"), [(0, 10, 0), (5, 10, 50), (10, 10, 100), (30, 10, 100)]
)
def test_issue_close_rate_curve(closed: int, opened: int, expected: float) -> None:
    ratio = IssueRatio(opened=opened, closed=closed, still_open=0, close_rate=closed / opened)
    result = health_score(perfect(issue_ratio=ratio))
    assert component(result, "issue_close_rate").score == pytest.approx(expected)


@pytest.mark.parametrize(("per_month", "expected"), [(0, 0), (0.25, 25), (1, 100), (4, 100)])
def test_release_cadence_curve(per_month: float, expected: float) -> None:
    cadence = ReleaseCadence(
        count=1 if per_month else 0,
        per_month=per_month,
        median_days_between=None,
        latest_tag=None,
        latest_published_at=None,
    )
    result = health_score(perfect(release_cadence=cadence))
    assert component(result, "release_cadence").score == pytest.approx(expected)


def test_interpolate_clamps_outside_the_curve() -> None:
    curve = ((10.0, 40.0), (20.0, 80.0))
    assert interpolate(-5, curve) == 40
    assert interpolate(15, curve) == 60
    assert interpolate(99, curve) == 80


# --- aggregation ------------------------------------------------------------------------


def test_perfect_metrics_score_100_with_full_coverage() -> None:
    result = health_score(perfect())
    assert result.score == 100
    assert result.grade == "A"
    assert result.coverage == 1.0
    assert [c.key for c in result.components] == [
        "activity",
        "bus_factor",
        "contributors",
        "pr_merge_time",
        "pr_review_wait",
        "issue_first_response",
        "issue_close_rate",
        "release_cadence",
    ]
    assert sum(c.weight for c in result.components) == 100


def test_score_is_weighted_mean() -> None:
    # activity (w=20) scores 0, everything else 100 -> 80.
    result = health_score(perfect(commit_activity=activity(0)))
    assert result.score == 80
    assert result.grade == "B"


def test_unmeasurable_components_are_dropped_and_renormalised() -> None:
    # No PRs at all and no sampled issues / opened issues: 15 + 10 + 15 + 5 = 45 weight missing.
    metrics = perfect(
        pr_merge_time=durations(None, count=0),
        pr_review_wait=sampled(None, count=0),
        issue_first_response=sampled(None, count=0),
        issue_ratio=IssueRatio(opened=0, closed=0, still_open=0, close_rate=None),
        commit_activity=activity(0),  # w=20 scores 0 out of the remaining 55
    )
    result = health_score(metrics)
    for key in ("pr_merge_time", "pr_review_wait", "issue_first_response", "issue_close_rate"):
        assert component(result, key).score is None
    assert result.coverage == pytest.approx(55 / 100)
    assert result.score == round(100 * 35 / 55)  # 64
    assert component(result, "pr_merge_time").detail == "no pull requests in window"
    assert component(result, "issue_close_rate").detail == "no issues opened in window"


def test_measurable_but_bad_scores_zero_not_none() -> None:
    # Every sampled issue / PR is still waiting; open PRs exist but none was merged.
    metrics = perfect(
        pr_merge_time=durations(None, count=0, pending=3),
        pr_review_wait=sampled(None, count=0, pending=4),
        issue_first_response=sampled(None, count=0, pending=5),
    )
    result = health_score(metrics)
    assert component(result, "pr_merge_time").score == 0
    assert component(result, "pr_review_wait").score == 0
    assert component(result, "issue_first_response").score == 0
    assert component(result, "issue_first_response").detail == "no issue answered yet; 5 waiting"
    assert result.coverage == 1.0
    assert result.score == 60  # (100 - 15 - 10 - 15)


def test_custom_weights_zero_weight_component_is_ignored() -> None:
    weights = HealthWeights(activity=0)
    result = health_score(perfect(commit_activity=activity(0)), weights)
    assert component(result, "activity").weight == 0
    assert component(result, "activity").score == 0  # still reported
    assert result.score == 100
    assert result.coverage == 1.0


def test_custom_weights_change_the_balance() -> None:
    weights = HealthWeights(
        activity=1,
        bus_factor=1,
        contributors=0,
        pr_merge_time=0,
        pr_review_wait=0,
        issue_first_response=0,
        issue_close_rate=0,
        release_cadence=0,
    )
    bus = BusFactor(value=1, total_commits=10, top_authors=())
    result = health_score(perfect(bus_factor=bus), weights)
    assert result.score == 60  # (100 + 20) / 2


def test_no_measurable_component_gives_zero_f_and_no_coverage() -> None:
    weights = HealthWeights(
        activity=0,
        bus_factor=0,
        contributors=0,
        pr_merge_time=1,
        pr_review_wait=0,
        issue_first_response=0,
        issue_close_rate=0,
        release_cadence=0,
    )
    result = health_score(perfect(pr_merge_time=durations(None, count=0)), weights)
    assert (result.score, result.grade, result.coverage) == (0, "F", 0.0)


def test_empty_snapshot_scores_zero() -> None:
    snapshot = _snapshot()
    result = health_score(compute_metrics(snapshot))
    assert result.score == 0
    assert result.grade == "F"
    # Activity, bus factor, contributors and releases are measurable (and zero).
    assert result.coverage == pytest.approx(55 / 100)
    assert component(result, "bus_factor").detail == "no human commits in window"
    assert component(result, "release_cadence").detail == "no releases in window"


def test_from_compute_metrics_end_to_end() -> None:
    snapshot = _snapshot(
        commits=(
            *(commit("alice", dt(2024, 1, d)) for d in range(2, 12)),
            commit("bob", dt(2024, 1, 20)),
        ),
        pull_requests=(pr(1, dt(2024, 1, 3), merged=dt(2024, 1, 4)),),
        issues=(issue(7, dt(2024, 1, 5), closed=dt(2024, 1, 6)),),
        issue_responses=(issue_response(7, dt(2024, 1, 5, 12)),),
        releases=(release("v1.2.0", dt(2024, 1, 15)),),
    )
    result = health_score(compute_metrics(snapshot))
    assert component(result, "pr_merge_time").detail == "median 1.0d to merge (n=1)"
    assert component(result, "issue_first_response").score == 100
    assert component(result, "issue_close_rate").detail == "close rate 1.00 (1 closed / 1 opened)"
    assert component(result, "release_cadence").detail.endswith("(1, latest v1.2.0)")
    assert component(result, "pr_review_wait").score is None
    # Window Jan 1 .. Jan 29 = 28 days = 4.0 weeks -> 11 / 4 = 2.75 -> "2.8".
    # (5 buckets, since Monday Jan 29 opens its own, but the detail shows window length.)
    assert component(result, "activity").detail == "2.8 commits/week (11 over 4.0 weeks)"
    assert component(result, "contributors").detail == "2 active contributors"
    assert 0 < result.coverage < 1
    assert 0 <= result.score <= 100


def test_duration_detail_mentions_pending() -> None:
    result = health_score(perfect(pr_merge_time=durations(31.5, count=247, pending=12)))
    assert component(result, "pr_merge_time").detail == "median 1.3d to merge (n=247, 12 pending)"


def test_merge_time_is_not_penalised_for_pending() -> None:
    # The pending penalty applies only to review wait / first response.
    result = health_score(perfect(pr_merge_time=durations(1.0, count=4, pending=96)))
    assert component(result, "pr_merge_time").score == 100


@pytest.mark.parametrize(
    ("median", "count", "pending", "expected"),
    [
        (4.6, 4, 96, 4.0),  # curve 100 (<= 24 h) * 4 / 100
        (180.0, 3, 1, 37.5),  # curve 50 * 3 / 4
        (1.0, 10, 0, 100.0),  # nothing waiting -> no penalty
    ],
)
@pytest.mark.parametrize("key", ["pr_review_wait", "issue_first_response"])
def test_wait_components_penalise_pending(
    key: str, median: float, count: int, pending: int, expected: float
) -> None:
    # score = curve(median) * count / (count + pending)
    result = health_score(perfect(**{key: sampled(median, count=count, pending=pending)}))
    assert component(result, key).score == pytest.approx(expected)


def test_wait_detail_mentions_waiting() -> None:
    result = health_score(perfect(pr_review_wait=sampled(4.6, count=4, pending=3)))
    assert (
        component(result, "pr_review_wait").detail == "median 4.6h to first review (n=4, 3 waiting)"
    )


def test_unanswered_closed_does_not_affect_score() -> None:
    # Closed / merged without a response: informational only.
    stats = SampledDurationStats(
        count=2,
        median_hours=1.0,
        p90_hours=1.0,
        pending=0,
        sample_size=12,
        unanswered_closed=10,
    )
    result = health_score(perfect(pr_review_wait=stats, issue_first_response=stats))
    assert component(result, "pr_review_wait").score == 100
    assert component(result, "issue_first_response").score == 100
    assert component(result, "pr_review_wait").detail == "median 1.0h to first review (n=2)"


# --- grades -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("score", "grade"),
    [
        (100, "A"),
        (85, "A"),
        (84, "B"),
        (70, "B"),
        (69, "C"),
        (55, "C"),
        (54, "D"),
        (40, "D"),
        (39, "F"),
        (0, "F"),
    ],
)
def test_grade_boundaries(score: int, grade: str) -> None:
    assert grade_for(score) == grade


def test_score_rounds_half_up() -> None:
    # Only activity counts, so the score is the activity component itself.
    weights = HealthWeights(
        activity=1,
        bus_factor=0,
        contributors=0,
        pr_merge_time=0,
        pr_review_wait=0,
        issue_first_response=0,
        issue_close_rate=0,
        release_cadence=0,
    )
    result = health_score(perfect(commit_activity=activity(2.85)), weights)  # 64.25
    assert result.score == 64
    result = health_score(perfect(commit_activity=activity(1.75)), weights)  # 52.5 -> 53, not 52
    assert result.score == 53


# --- weight validation ------------------------------------------------------------------


def test_default_weights_sum_to_100() -> None:
    assert sum(HealthWeights().model_dump().values()) == 100


def test_negative_weight_is_rejected() -> None:
    with pytest.raises(ValidationError):
        HealthWeights(activity=-1)


def test_all_zero_weights_are_rejected() -> None:
    with pytest.raises(ValidationError, match="at least one health weight must be positive"):
        HealthWeights(
            activity=0,
            bus_factor=0,
            contributors=0,
            pr_merge_time=0,
            pr_review_wait=0,
            issue_first_response=0,
            issue_close_rate=0,
            release_cadence=0,
        )


def test_weights_are_frozen() -> None:
    weights = HealthWeights()
    with pytest.raises(ValidationError):
        weights.activity = 5  # type: ignore[misc]


# --- helpers ----------------------------------------------------------------------------


def _snapshot(**fields: Any) -> RepoSnapshot:
    repo = Repo(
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
    return RepoSnapshot(repo=repo, since=SINCE, fetched_at=UNTIL, **fields)
