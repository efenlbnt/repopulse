"""Tests for ``pr_merge_time`` and ``pr_review_wait`` (durations in hours)."""

from datetime import datetime, timedelta, timezone

import pytest

from repopulse.metrics import pr_merge_time, pr_review_wait
from tests.metrics_factories import dt, pr, pr_response

SINCE = dt(2024, 1, 1)
UNTIL = dt(2024, 3, 31)
T0 = dt(2024, 2, 1, 10)  # a base timestamp well inside the window
ONE_S = timedelta(seconds=1)


def _h(hours: float) -> timedelta:
    return timedelta(hours=hours)


# --- pr_merge_time -------------------------------------------------------------------------


def test_merge_time_no_prs() -> None:
    result = pr_merge_time([], SINCE, UNTIL)
    assert result.count == 0
    assert result.median_hours is None
    assert result.p90_hours is None
    assert result.pending == 0


def test_merge_time_single_pr() -> None:
    # One PR merged 3 h after creation -> median = p90 = 3.0.
    result = pr_merge_time([pr(1, T0, merged=T0 + _h(3))], SINCE, UNTIL)
    assert result.count == 1
    assert result.median_hours == pytest.approx(3.0)
    assert result.p90_hours == pytest.approx(3.0)


def test_merge_time_median_and_p90_interpolation() -> None:
    # Merge times 1..10 h. Inclusive percentiles (position = (n-1) * q):
    #   median: pos 4.5 -> 5 + 0.5 * (6 - 5) = 5.5
    #   p90:    pos 8.1 -> 9 + 0.1 * (10 - 9) = 9.1
    prs = [pr(n, T0, merged=T0 + _h(n)) for n in range(10, 0, -1)]  # unsorted input
    result = pr_merge_time(prs, SINCE, UNTIL)
    assert result.count == 10
    assert result.median_hours == pytest.approx(5.5)
    assert result.p90_hours == pytest.approx(9.1)


def test_merge_time_two_values() -> None:
    # [2, 6]: median pos 0.5 -> 4.0; p90 pos 0.9 -> 2 + 0.9 * 4 = 5.6.
    prs = [pr(1, T0, merged=T0 + _h(2)), pr(2, T0, merged=T0 + _h(6))]
    result = pr_merge_time(prs, SINCE, UNTIL)
    assert result.median_hours == pytest.approx(4.0)
    assert result.p90_hours == pytest.approx(5.6)


def test_merge_time_filters_by_merged_at_window_edges() -> None:
    # Created long before `since` but merged exactly at `since` -> counted (24 h).
    # Merged exactly at `until` -> counted (12 h).
    # Merged 1 s before `since` / 1 s after `until` -> excluded.
    prs = [
        pr(1, SINCE - _h(24), merged=SINCE),
        pr(2, UNTIL - _h(12), merged=UNTIL),
        pr(3, SINCE - _h(48), merged=SINCE - ONE_S),
        pr(4, UNTIL - _h(1), merged=UNTIL + ONE_S),
    ]
    result = pr_merge_time(prs, SINCE, UNTIL)
    assert result.count == 2
    assert result.median_hours == pytest.approx(18.0)  # median of [12, 24]


def test_merge_time_pending_counts_open_non_draft_created_in_window() -> None:
    # pending: #10 (open, created in window) and #11 (open, created exactly at until) -> 2.
    # Not pending: #12 draft, #13 created before since, #14 closed without merge.
    # Merged: #1 (5 h).
    prs = [
        pr(1, T0, merged=T0 + _h(5)),
        pr(10, T0),
        pr(11, UNTIL),
        pr(12, T0, draft=True),
        pr(13, SINCE - ONE_S),
        pr(14, T0, closed=T0 + _h(1)),
    ]
    result = pr_merge_time(prs, SINCE, UNTIL)
    assert result.count == 1
    assert result.median_hours == pytest.approx(5.0)
    assert result.pending == 2


def test_merge_time_only_open_prs() -> None:
    # Nothing merged yet: no stats, but the open PR is pending.
    result = pr_merge_time([pr(1, T0)], SINCE, UNTIL)
    assert (result.count, result.median_hours, result.p90_hours, result.pending) == (
        0,
        None,
        None,
        1,
    )


def test_merge_time_non_utc_offset() -> None:
    # Created 12:00 +03:00 (= 09:00 UTC), merged 12:00 UTC -> 3.0 h, not 0.
    istanbul = timezone(timedelta(hours=3))
    created = datetime(2024, 2, 1, 12, 0, tzinfo=istanbul)
    result = pr_merge_time([pr(1, created, merged=dt(2024, 2, 1, 12))], SINCE, UNTIL)
    assert result.median_hours == pytest.approx(3.0)


# --- pr_review_wait ------------------------------------------------------------------------


def test_review_wait_no_prs() -> None:
    result = pr_review_wait([], [], SINCE, UNTIL)
    assert result.sample_size == 0
    assert result.count == 0
    assert result.median_hours is None
    assert result.p90_hours is None
    assert result.pending == 0


def test_review_wait_sampling_disabled() -> None:
    # PRs exist but none was sampled (no responses) -> nothing is considered.
    result = pr_review_wait([pr(1, T0), pr(2, T0)], [], SINCE, UNTIL)
    assert (result.sample_size, result.count, result.pending) == (0, 0, 0)
    assert result.median_hours is None


def test_review_wait_hand_computed() -> None:
    # Considered (sampled, non-draft, created in window): #1, #2, #3 -> sample_size 3.
    #   #1 reviewed after 2 h, #2 after 6 h, #3 not reviewed -> pending 1.
    #   durations [2, 6]: median 4.0, p90 2 + 0.9 * 4 = 5.6.
    # Ignored: #4 not sampled, #5 draft, #6 created before since, #99 response without PR.
    prs = [
        pr(1, T0),
        pr(2, T0),
        pr(3, T0),
        pr(4, T0),
        pr(5, T0, draft=True),
        pr(6, SINCE - ONE_S),
    ]
    responses = [
        pr_response(1, T0 + _h(2)),
        pr_response(2, T0 + _h(6)),
        pr_response(3, None),
        pr_response(5, T0 + _h(1)),
        pr_response(6, T0 + _h(1)),
        pr_response(99, T0 + _h(1)),
    ]
    result = pr_review_wait(prs, responses, SINCE, UNTIL)
    assert result.sample_size == 3
    assert result.count == 2
    assert result.pending == 1
    assert result.median_hours == pytest.approx(4.0)
    assert result.p90_hours == pytest.approx(5.6)


def test_review_wait_created_at_window_edges() -> None:
    # Created exactly at since (wait 1 h) and exactly at until (wait 3 h) -> both counted;
    # created 1 s after until -> excluded. median of [1, 3] = 2.0.
    prs = [pr(1, SINCE), pr(2, UNTIL), pr(3, UNTIL + ONE_S)]
    responses = [
        pr_response(1, SINCE + _h(1)),
        pr_response(2, UNTIL + _h(3)),
        pr_response(3, UNTIL + _h(1)),
    ]
    result = pr_review_wait(prs, responses, SINCE, UNTIL)
    assert result.sample_size == 2
    assert result.count == 2
    assert result.median_hours == pytest.approx(2.0)


def test_review_wait_all_pending() -> None:
    # Sampled but none reviewed: count 0 -> None stats, pending 2.
    result = pr_review_wait(
        [pr(1, T0), pr(2, T0)], [pr_response(1, None), pr_response(2, None)], SINCE, UNTIL
    )
    assert (result.sample_size, result.count, result.pending) == (2, 0, 2)
    assert result.median_hours is None
    assert result.p90_hours is None


def test_review_wait_non_utc_offset() -> None:
    # Review at 10:30 -02:00 == 12:30 UTC; created 10:00 UTC -> 2.5 h.
    minus_two = timezone(timedelta(hours=-2))
    reviewed = datetime(2024, 2, 1, 10, 30, tzinfo=minus_two)
    result = pr_review_wait([pr(1, T0)], [pr_response(1, reviewed)], SINCE, UNTIL)
    assert result.median_hours == pytest.approx(2.5)


# --- bot authors and unanswered closed PRs -------------------------------------------------


def test_merge_time_excludes_bot_authors() -> None:
    # #1 human (2 h) and #2 deleted account (author None, 4 h) count; #3 dependabot is
    # skipped for merged and #4 bot is skipped for pending. median [2, 4] = 3.0.
    prs = [
        pr(1, T0, merged=T0 + _h(2)),
        pr(2, T0, merged=T0 + _h(4), author=None),
        pr(3, T0, merged=T0 + _h(100), author="dependabot[bot]", bot=True),
        pr(4, T0, author="pre-commit-ci[bot]", bot=True),
        pr(5, T0),
    ]
    result = pr_merge_time(prs, SINCE, UNTIL)
    assert (result.count, result.pending) == (2, 1)
    assert result.median_hours == pytest.approx(3.0)


def test_review_wait_excludes_bot_authors() -> None:
    # Bot PRs (#2 reviewed, #3 unreviewed) are ignored entirely; #4 (deleted author) counts.
    prs = [
        pr(1, T0),
        pr(2, T0, author="dependabot[bot]", bot=True),
        pr(3, T0, author="github-actions", bot=True),
        pr(4, T0, author=None),
    ]
    responses = [
        pr_response(1, T0 + _h(2)),
        pr_response(2, T0 + _h(50)),
        pr_response(3, None),
        pr_response(4, T0 + _h(4)),
    ]
    result = pr_review_wait(prs, responses, SINCE, UNTIL)
    assert (result.sample_size, result.count, result.pending, result.unanswered_closed) == (
        2,
        2,
        0,
        0,
    )
    assert result.median_hours == pytest.approx(3.0)


def test_review_wait_unreviewed_closed_or_merged_is_not_pending() -> None:
    # #1 reviewed (1 h); #2 open & unreviewed -> pending;
    # #3 merged & #4 closed without review -> unanswered_closed (never get a review).
    prs = [
        pr(1, T0, merged=T0 + _h(5)),
        pr(2, T0),
        pr(3, T0, merged=T0 + _h(1)),
        pr(4, T0, closed=T0 + _h(1)),
    ]
    responses = [
        pr_response(1, T0 + _h(1)),
        pr_response(2, None),
        pr_response(3, None),
        pr_response(4, None),
    ]
    result = pr_review_wait(prs, responses, SINCE, UNTIL)
    assert result.count == 1
    assert result.pending == 1
    assert result.unanswered_closed == 2
    assert result.sample_size == result.count + result.pending + result.unanswered_closed == 4
    assert result.median_hours == pytest.approx(1.0)


def test_review_wait_only_unanswered_closed() -> None:
    # Nothing reviewed and nothing open: no stats, nothing pending.
    result = pr_review_wait([pr(1, T0, merged=T0 + _h(1))], [pr_response(1, None)], SINCE, UNTIL)
    assert (result.sample_size, result.count, result.pending, result.unanswered_closed) == (
        1,
        0,
        0,
        1,
    )
    assert result.median_hours is None
