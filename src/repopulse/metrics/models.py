"""Output models of the metrics engine: frozen, serialisable Pydantic models."""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class WeekBucket(_Frozen):
    """Number of commits authored in one ISO week (Monday start, UTC)."""

    week_start: date
    commits: int


class WeeklyActivity(_Frozen):
    """Commits per ISO week across the analysis window (empty weeks included)."""

    weeks: tuple[WeekBucket, ...]
    total: int
    window_weeks: float
    """Window length in weeks: ``(until - since) / 7 days`` (``0.0`` when ``<= 0``)."""
    average_per_week: float


class ActiveContributors(_Frozen):
    """Distinct non-bot commit authors in the window."""

    count: int
    logins: tuple[str, ...]
    """Author keys (login, or lower-cased e-mail), by commit count desc then alphabetically."""


class AuthorShare(_Frozen):
    """One author's share of the (non-bot) commits."""

    author: str
    commits: int
    share: float
    """Fraction of all non-bot commits, in ``[0, 1]``."""


class BusFactor(_Frozen):
    """Smallest number of authors that together made ``threshold`` of the commits."""

    value: int
    total_commits: int
    top_authors: tuple[AuthorShare, ...]


class DurationStats(_Frozen):
    """Robust summary of a set of durations, in hours."""

    count: int
    median_hours: float | None
    p90_hours: float | None
    pending: int = 0
    """Items still waiting (no response / review / merge yet); not part of ``count``."""


class SampledDurationStats(DurationStats):
    """:class:`DurationStats` computed on a sample of the items."""

    sample_size: int
    """Number of sampled items considered (``count + pending + unanswered_closed``)."""
    unanswered_closed: int = 0
    """Sampled items closed / merged without ever getting a response; informational only
    (not part of ``count`` or ``pending`` and not used by the health score)."""


class IssueRatio(_Frozen):
    """Non-bot issues opened vs. closed in the window."""

    opened: int
    closed: int
    still_open: int
    close_rate: float | None


class ReleaseCadence(_Frozen):
    """How often (non-draft) releases are published."""

    count: int
    per_month: float
    median_days_between: float | None
    latest_tag: str | None
    latest_published_at: datetime | None


class NewContributors(_Frozen):
    """Active contributors whose whole contribution history falls inside the window."""

    new: int
    active: int
    ratio: float | None
    logins: tuple[str, ...]


class HistogramBucket(_Frozen):
    """Number of items whose value falls in the half-open range ``[lower_hours, upper_hours)``."""

    label: str
    lower_hours: float
    upper_hours: float | None
    """Exclusive upper bound; ``None`` for the open-ended last bucket."""
    count: int


class CommitAuthorDistribution(_Frozen):
    """Non-bot commits per author: the most prolific authors plus an "others" remainder."""

    top: tuple[AuthorShare, ...]
    other_authors: int
    """Number of authors not listed in ``top``."""
    other_commits: int
    """Commits made by those authors."""
    total_commits: int


class Distributions(_Frozen):
    """Distribution data behind the report charts (fixed buckets, so always the same shape)."""

    pr_merge_time: tuple[HistogramBucket, ...]
    open_issue_age: tuple[HistogramBucket, ...]
    commit_authors: CommitAuthorDistribution


class RepoMetrics(_Frozen):
    """All metrics for one repository snapshot."""

    repo: str
    since: datetime
    until: datetime
    window_days: float
    commit_activity: WeeklyActivity
    active_contributors: ActiveContributors
    bus_factor: BusFactor
    pr_merge_time: DurationStats
    pr_review_wait: SampledDurationStats
    issue_first_response: SampledDurationStats
    issue_ratio: IssueRatio
    release_cadence: ReleaseCadence
    new_contributors: NewContributors
    distributions: Distributions
