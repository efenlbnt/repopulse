"""Small, dependency-free robust statistics helpers."""

from collections.abc import Sequence
from datetime import datetime

from repopulse.metrics.models import DurationStats


def percentile(values: Sequence[float], q: float) -> float:
    """Return the ``q``-th percentile of ``values`` using linear interpolation.

    Definition:
        The value below which ``q`` percent of the observations fall, interpolating
        linearly between the two nearest ranks. Identical to numpy's default
        (``method="linear"``) and ``statistics.quantiles(method="inclusive")``.

    Formula:
        With ``x`` sorted ascending and ``n = len(x)``:
        ``h = (n - 1) * q / 100``, ``lo = floor(h)``,
        ``P(q) = x[lo] + (h - lo) * (x[lo + 1] - x[lo])``.
        The median is ``P(50)``.

    Raises:
        ValueError: if ``values`` is empty or ``q`` is outside ``[0, 100]``.
    """
    if not values:
        msg = "percentile() of an empty sequence"
        raise ValueError(msg)
    if not 0 <= q <= 100:
        msg = f"q must be in [0, 100], got {q}"
        raise ValueError(msg)
    ordered = sorted(values)
    h = (len(ordered) - 1) * q / 100
    lo = int(h)
    if lo + 1 >= len(ordered):
        return float(ordered[lo])
    return float(ordered[lo] + (h - lo) * (ordered[lo + 1] - ordered[lo]))


def hours_between(start: datetime, end: datetime) -> float:
    """Return ``end - start`` in hours, clamped at 0 (guards against clock skew)."""
    return max((end - start).total_seconds() / 3600, 0.0)


def summarize_durations(hours: Sequence[float], pending: int = 0) -> DurationStats:
    """Summarise durations (hours) as count / median / p90.

    Definition:
        Robust summary of a duration distribution; medians and p90 are used instead of
        the mean because review / merge times are heavily right-skewed.

    Formula:
        ``count = len(hours)``, ``median = P(50)``, ``p90 = P(90)`` (see :func:`percentile`);
        both are ``None`` when ``count == 0``.
    """
    if not hours:
        return DurationStats(count=0, median_hours=None, p90_hours=None, pending=pending)
    return DurationStats(
        count=len(hours),
        median_hours=percentile(hours, 50),
        p90_hours=percentile(hours, 90),
        pending=pending,
    )
