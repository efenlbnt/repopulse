"""Tests for ``weekly_commit_activity`` (hand-computed expectations)."""

from datetime import date, datetime, timedelta, timezone

import pytest

from repopulse.metrics import weekly_commit_activity
from tests.metrics_factories import commit, dt

# 2024-01-01 is a Monday; the window covers exactly two ISO weeks.
SINCE = dt(2024, 1, 1)
UNTIL = dt(2024, 1, 14, 23, 59, 59)
WEEK1 = date(2024, 1, 1)
WEEK2 = date(2024, 1, 8)


def _buckets(since: datetime, until: datetime, *commits_at: datetime) -> list[tuple[date, int]]:
    result = weekly_commit_activity([commit(at=at) for at in commits_at], since, until)
    return [(b.week_start, b.commits) for b in result.weeks]


def test_empty_repo_has_zero_filled_weeks() -> None:
    # No commits: both weeks of the window still appear with 0; average 0 / ~2 weeks = 0.0.
    result = weekly_commit_activity([], SINCE, UNTIL)
    assert [(b.week_start, b.commits) for b in result.weeks] == [(WEEK1, 0), (WEEK2, 0)]
    assert result.total == 0
    assert result.average_per_week == 0.0


def test_counts_per_week_and_average() -> None:
    # Week 1: Jan 2, Jan 3 -> 2; week 2: Jan 10 -> 1. Total 3.
    # Window = 14 days - 1 s = 1_209_599 s = 1_209_599 / 604_800 weeks (~1.9999983);
    # average = 3 / that = 3 * 604_800 / 1_209_599 (~1.5000012).
    commits = [commit(at=dt(2024, 1, 2)), commit(at=dt(2024, 1, 3)), commit(at=dt(2024, 1, 10))]
    result = weekly_commit_activity(commits, SINCE, UNTIL)
    assert [(b.week_start, b.commits) for b in result.weeks] == [(WEEK1, 2), (WEEK2, 1)]
    assert result.total == 3
    assert result.window_weeks == pytest.approx(1_209_599 / 604_800)
    assert result.average_per_week == pytest.approx(3 * 604_800 / 1_209_599)


def test_empty_weeks_in_the_middle_are_included() -> None:
    # Window Jan 1 00:00 .. Jan 28 23:00 -> 4 buckets; commits only in weeks 1 and 4.
    # Window length = 27 d 23 h = 671 h = 671 / 168 weeks (~3.994);
    # average = 2 / (671 / 168) = 336 / 671 (~0.50075).
    result = weekly_commit_activity(
        [commit(at=dt(2024, 1, 1, 9)), commit(at=dt(2024, 1, 25))], SINCE, dt(2024, 1, 28, 23)
    )
    assert [(b.week_start, b.commits) for b in result.weeks] == [
        (date(2024, 1, 1), 1),
        (date(2024, 1, 8), 0),
        (date(2024, 1, 15), 0),
        (date(2024, 1, 22), 1),
    ]
    assert result.window_weeks == pytest.approx(671 / 168)
    assert result.average_per_week == pytest.approx(336 / 671)


def test_week_boundary_sunday_night_vs_monday_midnight() -> None:
    # Sunday 23:59 UTC belongs to the week starting Mon Jan 1;
    # Monday 00:00 UTC starts the next week (Jan 8).
    assert _buckets(SINCE, UNTIL, dt(2024, 1, 7, 23, 59), dt(2024, 1, 8, 0, 0)) == [
        (WEEK1, 1),
        (WEEK2, 1),
    ]


def test_window_edges_are_inclusive_and_outside_is_excluded() -> None:
    # Exactly `since` and exactly `until` count; 1 s before / after do not.
    # Week 1 gets the `since` commit, week 2 the `until` commit.
    one_s = timedelta(seconds=1)
    result = weekly_commit_activity(
        [
            commit(at=SINCE),
            commit(at=UNTIL),
            commit(at=SINCE - one_s),
            commit(at=UNTIL + one_s),
        ],
        SINCE,
        UNTIL,
    )
    assert [(b.week_start, b.commits) for b in result.weeks] == [(WEEK1, 1), (WEEK2, 1)]
    assert result.total == 2


def test_mid_week_window_spans_from_since_week_to_until_week() -> None:
    # Since = Wed Jan 3, until = Tue Jan 9 -> weeks Jan 1 and Jan 8 (2 buckets).
    # The Jan 2 commit is in the Jan 1 week but before `since`, so it is excluded.
    result = weekly_commit_activity(
        [commit(at=dt(2024, 1, 2)), commit(at=dt(2024, 1, 4))], dt(2024, 1, 3), dt(2024, 1, 9)
    )
    assert [(b.week_start, b.commits) for b in result.weeks] == [(WEEK1, 1), (WEEK2, 0)]
    assert result.total == 1
    # Window = 6 days = 6/7 week -> average = 1 / (6/7) = 7/6 (not 1 / 2 buckets).
    assert result.average_per_week == pytest.approx(7 / 6)


def test_non_utc_offset_is_bucketed_by_utc_week() -> None:
    # Mon 2024-01-08 01:30 +03:00 == Sun 2024-01-07 22:30 UTC -> week of Jan 1.
    istanbul = timezone(timedelta(hours=3))
    at = datetime(2024, 1, 8, 1, 30, tzinfo=istanbul)
    assert _buckets(SINCE, UNTIL, at) == [(WEEK1, 1), (WEEK2, 0)]


def test_non_utc_window_bounds_use_utc_weeks() -> None:
    # since = Mon Jan 8 01:00 +03:00 == Sun Jan 7 22:00 UTC, so the first bucket is the
    # UTC week of Jan 1; until = Jan 14 23:59 UTC -> buckets Jan 1 and Jan 8.
    istanbul = timezone(timedelta(hours=3))
    since = datetime(2024, 1, 8, 1, 0, tzinfo=istanbul)
    assert _buckets(since, UNTIL, dt(2024, 1, 7, 23)) == [(WEEK1, 1), (WEEK2, 0)]


def test_bot_commits_are_counted_as_activity() -> None:
    # Bots are excluded from contributor metrics but included in commit activity: 2 commits.
    commits = [commit("dependabot[bot]", dt(2024, 1, 2), bot=True), commit("alice", dt(2024, 1, 2))]
    assert weekly_commit_activity(commits, SINCE, UNTIL).total == 2


def test_uses_authored_at_not_committed_at() -> None:
    # Authored inside the window but committed after it -> counted;
    # authored before the window but committed inside it -> not counted.
    commits = [
        commit(at=dt(2024, 1, 3), committed_at=dt(2024, 2, 1)),
        commit(at=dt(2023, 12, 20), committed_at=dt(2024, 1, 3)),
    ]
    result = weekly_commit_activity(commits, SINCE, UNTIL)
    assert result.total == 1
    assert result.weeks[0].commits == 1


def test_average_uses_window_length_not_bucket_count() -> None:
    # 90-day window starting Wed 2024-01-03 -> until Tue 2024-04-02: 14 week buckets,
    # but only 90 / 7 (~12.857) real weeks. 90 commits (one per day from Jan 3):
    # average = 90 / (90 / 7) = 7.0, whereas 90 / 14 buckets would give ~6.43.
    since = dt(2024, 1, 3)
    until = since + timedelta(days=90)
    commits = [commit(at=since + timedelta(days=i)) for i in range(90)]
    result = weekly_commit_activity(commits, since, until)
    assert len(result.weeks) == 14
    assert result.total == 90
    assert result.window_weeks == pytest.approx(90 / 7)
    assert result.average_per_week == pytest.approx(7.0)


@pytest.mark.parametrize("until_offset", [timedelta(0), timedelta(days=-1)])
def test_empty_or_inverted_window_has_zero_average(until_offset: timedelta) -> None:
    # Window length <= 0 -> window_weeks clamps to 0.0 and average is defined as 0.0.
    # since == until: the commit exactly at `since` is still counted in `total`.
    result = weekly_commit_activity([commit(at=SINCE)], SINCE, SINCE + until_offset)
    assert result.average_per_week == 0.0
    assert result.window_weeks == 0.0
