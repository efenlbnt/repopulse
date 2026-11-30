"""Pure metric functions: Pydantic models in, Pydantic models out; no network or disk I/O.

All windows are closed intervals ``[since, until]``; functions never read the clock.
Durations are expressed in hours unless stated otherwise.
"""

from repopulse.metrics.activity import weekly_commit_activity
from repopulse.metrics.contributors import active_contributors, bus_factor, new_contributor_ratio
from repopulse.metrics.engine import compute_metrics
from repopulse.metrics.health import HealthComponent, HealthScore, HealthWeights, health_score
from repopulse.metrics.issues import issue_first_response, issue_ratio
from repopulse.metrics.models import (
    ActiveContributors,
    AuthorShare,
    BusFactor,
    DurationStats,
    IssueRatio,
    NewContributors,
    ReleaseCadence,
    RepoMetrics,
    SampledDurationStats,
    WeekBucket,
    WeeklyActivity,
)
from repopulse.metrics.pulls import pr_merge_time, pr_review_wait
from repopulse.metrics.releases import release_cadence
from repopulse.metrics.stats import percentile

__all__ = [
    "ActiveContributors",
    "AuthorShare",
    "BusFactor",
    "DurationStats",
    "HealthComponent",
    "HealthScore",
    "HealthWeights",
    "IssueRatio",
    "NewContributors",
    "ReleaseCadence",
    "RepoMetrics",
    "SampledDurationStats",
    "WeekBucket",
    "WeeklyActivity",
    "active_contributors",
    "bus_factor",
    "compute_metrics",
    "health_score",
    "issue_first_response",
    "issue_ratio",
    "new_contributor_ratio",
    "percentile",
    "pr_merge_time",
    "pr_review_wait",
    "release_cadence",
    "weekly_commit_activity",
]
