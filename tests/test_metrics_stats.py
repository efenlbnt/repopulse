"""Tests for the robust statistics helpers."""

import statistics

import pytest

from repopulse.metrics import percentile
from repopulse.metrics.stats import hours_between, summarize_durations


def test_single_value_is_every_percentile() -> None:
    assert percentile([7.0], 0) == 7.0
    assert percentile([7.0], 50) == 7.0
    assert percentile([7.0], 90) == 7.0


def test_empty_raises() -> None:
    with pytest.raises(ValueError, match="empty"):
        percentile([], 50)


@pytest.mark.parametrize("q", [-1, 100.5])
def test_out_of_range_q_raises(q: float) -> None:
    with pytest.raises(ValueError, match="q must be"):
        percentile([1.0, 2.0], q)


def test_linear_interpolation_hand_computed() -> None:
    values = [10.0, 1.0, 4.0, 2.0]  # sorted: 1, 2, 4, 10
    assert percentile(values, 0) == 1.0
    assert percentile(values, 100) == 10.0
    assert percentile(values, 50) == 3.0  # h = 1.5 -> 2 + 0.5 * (4 - 2)
    assert percentile(values, 90) == pytest.approx(8.2)  # h = 2.7 -> 4 + 0.7 * 6


def test_matches_statistics_inclusive_method() -> None:
    values = [3.0, 1.0, 4.0, 1.0, 5.0, 9.0, 2.0, 6.0, 5.0, 3.0, 5.0]
    deciles = statistics.quantiles(values, n=10, method="inclusive")
    for i, expected in enumerate(deciles, start=1):
        assert percentile(values, i * 10) == pytest.approx(expected)
    assert percentile(values, 50) == statistics.median(values)


def test_summarize_durations() -> None:
    empty = summarize_durations([], pending=2)
    assert (empty.count, empty.median_hours, empty.p90_hours, empty.pending) == (0, None, None, 2)
    stats = summarize_durations([1.0, 2.0, 3.0])
    assert (stats.count, stats.median_hours, stats.pending) == (3, 2.0, 0)
    assert stats.p90_hours == pytest.approx(2.8)


def test_hours_between_clamps_negative() -> None:
    from datetime import UTC, datetime

    a = datetime(2024, 1, 1, tzinfo=UTC)
    b = datetime(2024, 1, 1, 6, tzinfo=UTC)
    assert hours_between(a, b) == 6.0
    assert hours_between(b, a) == 0.0
