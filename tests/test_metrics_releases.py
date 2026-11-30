"""Tests for ``release_cadence``."""

from datetime import datetime, timedelta, timezone

import pytest

from repopulse.metrics import release_cadence
from tests.metrics_factories import dt, release

# Jan 1 -> Mar 31 2024 = 31 + 29 + 30 = 90 days -> 90 / 30.4375 = 2.9569 months.
SINCE = dt(2024, 1, 1)
UNTIL = dt(2024, 3, 31)
MONTHS = 90 / 30.4375
ONE_S = timedelta(seconds=1)


def test_no_releases() -> None:
    result = release_cadence([], SINCE, UNTIL)
    assert result.count == 0
    assert result.per_month == pytest.approx(0.0)
    assert result.median_days_between is None
    assert result.latest_tag is None
    assert result.latest_published_at is None


def test_single_release() -> None:
    # One release -> no interval -> median None; per_month = 1 / 2.9569.
    result = release_cadence([release("v1.0", dt(2024, 2, 1))], SINCE, UNTIL)
    assert result.count == 1
    assert result.per_month == pytest.approx(1 / MONTHS)
    assert result.median_days_between is None
    assert result.latest_tag == "v1.0"
    assert result.latest_published_at == dt(2024, 2, 1)


def test_hand_computed_cadence() -> None:
    # Published Jan 1, Jan 11, Jan 31 (given unsorted) -> gaps 10 d, 20 d -> median 15.0.
    # count 3 -> per_month = 3 / 2.9569 = 1.0146. Latest = v1.2 (Jan 31).
    releases = [
        release("v1.2", dt(2024, 1, 31)),
        release("v1.0", dt(2024, 1, 1)),
        release("v1.1", dt(2024, 1, 11)),
    ]
    result = release_cadence(releases, SINCE, UNTIL)
    assert result.count == 3
    assert result.per_month == pytest.approx(3 / MONTHS)
    assert result.per_month == pytest.approx(1.0145833, rel=1e-6)
    assert result.median_days_between == pytest.approx(15.0)
    assert result.latest_tag == "v1.2"
    assert result.latest_published_at == dt(2024, 1, 31)


def test_drafts_excluded_prereleases_included() -> None:
    # Draft (even with a timestamp) is ignored; the prerelease counts.
    # Counted: v2.0-rc1 (Feb 1), v2.0 (Feb 3) -> gap 2 d -> median 2.0; latest v2.0.
    releases = [
        release("v2.0-rc1", dt(2024, 2, 1), prerelease=True),
        release("v2.0", dt(2024, 2, 3)),
        release("v2.1-draft", dt(2024, 3, 1), draft=True),
        release("v3-draft", None, draft=True),
    ]
    result = release_cadence(releases, SINCE, UNTIL)
    assert result.count == 2
    assert result.median_days_between == pytest.approx(2.0)
    assert result.latest_tag == "v2.0"


def test_only_drafts_is_like_no_releases() -> None:
    result = release_cadence([release("wip", None, draft=True)], SINCE, UNTIL)
    assert result.count == 0
    assert result.latest_tag is None


def test_window_edges_inclusive() -> None:
    # Exactly at since and exactly at until -> counted (gap 90 d);
    # 1 s before since / 1 s after until -> excluded. Latest = "end".
    releases = [
        release("start", SINCE),
        release("end", UNTIL),
        release("too-early", SINCE - ONE_S),
        release("too-late", UNTIL + ONE_S),
    ]
    result = release_cadence(releases, SINCE, UNTIL)
    assert result.count == 2
    assert result.median_days_between == pytest.approx(90.0)
    assert result.latest_tag == "end"
    assert result.latest_published_at == UNTIL


def test_fractional_day_intervals() -> None:
    # Gaps of 12 h (0.5 d) and 36 h (1.5 d) -> median 1.0 d.
    t = dt(2024, 2, 1)
    releases = [
        release("a", t),
        release("b", t + timedelta(hours=12)),
        release("c", t + timedelta(hours=48)),
    ]
    assert release_cadence(releases, SINCE, UNTIL).median_days_between == pytest.approx(1.0)


def test_even_number_of_intervals_median() -> None:
    # Gaps 1, 3, 5, 7 d -> median (3 + 5) / 2 = 4.0.
    t = dt(2024, 2, 1)
    days = [0, 1, 4, 9, 16]
    releases = [release(f"v{d}", t + timedelta(days=d)) for d in days]
    assert release_cadence(releases, SINCE, UNTIL).median_days_between == pytest.approx(4.0)


def test_non_utc_offset() -> None:
    # 2024-04-01 02:00 +03:00 == 2024-03-31 23:00 UTC -> after until (Mar 31 00:00), excluded.
    istanbul = timezone(timedelta(hours=3))
    late = release("late", datetime(2024, 4, 1, 2, 0, tzinfo=istanbul))
    # 2024-01-01 02:00 +01:00 == 2024-01-01 01:00 UTC -> inside.
    plus_one = timezone(timedelta(hours=1))
    early = release("early", datetime(2024, 1, 1, 2, 0, tzinfo=plus_one))
    result = release_cadence([late, early], SINCE, UNTIL)
    assert result.count == 1
    assert result.latest_tag == "early"
    assert result.latest_published_at == dt(2024, 1, 1, 1)
