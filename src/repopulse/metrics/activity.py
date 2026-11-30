"""Commit activity metrics."""

from collections import Counter
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta

from repopulse.metrics._common import in_window
from repopulse.metrics.models import WeekBucket, WeeklyActivity
from repopulse.models import Commit

_SECONDS_PER_WEEK = 7 * 24 * 3600


def _week_start(moment: datetime) -> date:
    day = moment.astimezone(UTC).date()
    return day - timedelta(days=day.weekday())


def weekly_commit_activity(
    commits: Iterable[Commit], since: datetime, until: datetime
) -> WeeklyActivity:
    """Count commits per ISO week over the analysis window.

    Definition:
        Number of commits (bots included) whose ``authored_at`` falls in the closed
        window ``[since, until]``, bucketed by ISO week (weeks start on Monday, UTC).
        Every week from the week containing ``since`` to the week containing ``until``
        is listed in order, including weeks with zero commits.

    Formula:
        ``commits(w) = |{c : since <= c.authored_at <= until, monday(c.authored_at) = w}|``
        ``total = sum_w commits(w)``
        ``window_weeks = max((until - since).total_seconds() / 604800, 0)``
        ``average_per_week = total / window_weeks`` (``0.0`` when ``window_weeks == 0``)

        The average divides by the real window length, not by the number of buckets:
        the first and last buckets are usually partial weeks, so dividing by the
        bucket count would understate the rate (90 days -> 14 buckets vs 12.86 weeks).
    """
    counts = Counter(
        _week_start(c.authored_at) for c in commits if in_window(c.authored_at, since, until)
    )
    weeks: list[WeekBucket] = []
    week = _week_start(since)
    last = _week_start(until)
    while week <= last:
        weeks.append(WeekBucket(week_start=week, commits=counts.get(week, 0)))
        week += timedelta(weeks=1)
    total = sum(counts.values())
    window_weeks = max((until - since).total_seconds() / _SECONDS_PER_WEEK, 0.0)
    average = total / window_weeks if window_weeks > 0 else 0.0
    return WeeklyActivity(
        weeks=tuple(weeks), total=total, window_weeks=window_weeks, average_per_week=average
    )
