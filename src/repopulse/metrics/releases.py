"""Release cadence metric."""

from collections.abc import Iterable
from datetime import datetime
from itertools import pairwise

from repopulse.metrics._common import in_window
from repopulse.metrics.models import ReleaseCadence
from repopulse.metrics.stats import percentile
from repopulse.models import Release

DAYS_PER_MONTH = 30.4375
"""Average Gregorian month length (365.25 / 12)."""


def release_cadence(
    releases: Iterable[Release], since: datetime, until: datetime
) -> ReleaseCadence:
    """How often releases are published.

    Definition:
        Non-draft releases (pre-releases included) whose ``published_at`` lies in
        ``[since, until]``. ``median_days_between`` is the median gap between
        consecutive releases in the window. ``latest_*`` describe the most recent of
        them (``None`` when there is none). Only GitHub Releases are read: a project
        that publishes only tags / registry packages reports ``count = 0`` (and scores
        0 in the health score; a deliberate choice).

    Formula:
        ``count = |R|``, ``per_month = count / (window_days / 30.4375)``
        (0 for an empty window), where ``window_days = (until - since) / 1 day``.
        With ``t_1 <= ... <= t_n`` the publish times:
        ``median_days_between = P50({t_{i+1} - t_i})`` in days (``None`` when ``n < 2``).
    """
    published = sorted(
        (r for r in releases if not r.draft and in_window(r.published_at, since, until)),
        key=lambda r: (r.published_at, r.tag_name),
    )
    times = [r.published_at for r in published if r.published_at is not None]
    count = len(times)
    window_days = (until - since).total_seconds() / 86400
    per_month = count / (window_days / DAYS_PER_MONTH) if window_days > 0 else 0.0
    gaps = [(b - a).total_seconds() / 86400 for a, b in pairwise(times)]
    latest = published[-1] if published else None
    return ReleaseCadence(
        count=count,
        per_month=per_month,
        median_days_between=percentile(gaps, 50) if gaps else None,
        latest_tag=latest.tag_name if latest else None,
        latest_published_at=latest.published_at if latest else None,
    )
