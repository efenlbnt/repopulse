"""Tests for ``issue_first_response`` and ``issue_ratio``."""

from datetime import datetime, timedelta, timezone

import pytest

from repopulse.metrics import issue_first_response, issue_ratio
from tests.metrics_factories import dt, issue, issue_response

SINCE = dt(2024, 1, 1)
UNTIL = dt(2024, 3, 31)
T0 = dt(2024, 2, 1, 10)
BEFORE = dt(2023, 12, 1)
ONE_S = timedelta(seconds=1)


def _h(hours: float) -> timedelta:
    return timedelta(hours=hours)


# --- issue_first_response ------------------------------------------------------------------


def test_first_response_no_issues() -> None:
    result = issue_first_response([], [], SINCE, UNTIL)
    assert (result.sample_size, result.count, result.pending) == (0, 0, 0)
    assert result.median_hours is None
    assert result.p90_hours is None


def test_first_response_sampling_disabled() -> None:
    # Issues exist but none was sampled -> nothing considered.
    result = issue_first_response([issue(1, T0)], [], SINCE, UNTIL)
    assert (result.sample_size, result.count, result.pending) == (0, 0, 0)


def test_first_response_single_issue() -> None:
    # One response after 4 h -> median = p90 = 4.0.
    result = issue_first_response([issue(1, T0)], [issue_response(1, T0 + _h(4))], SINCE, UNTIL)
    assert (result.sample_size, result.count, result.pending) == (1, 1, 0)
    assert result.median_hours == pytest.approx(4.0)
    assert result.p90_hours == pytest.approx(4.0)


def test_first_response_hand_computed() -> None:
    # Considered (sampled, created in window): #1..#4 -> sample_size 4.
    #   #1 1 h, #2 2 h, #3 10 h, #4 no response -> pending 1.
    #   durations [1, 2, 10]: median 2.0; p90 pos 0.9 * 2 = 1.8 -> 2 + 0.8 * 8 = 8.4.
    # Ignored: #5 not sampled, #6 created before since, #42 response without an issue.
    issues = [issue(n, T0) for n in (1, 2, 3, 4, 5)] + [issue(6, BEFORE)]
    responses = [
        issue_response(1, T0 + _h(1)),
        issue_response(2, T0 + _h(2)),
        issue_response(3, T0 + _h(10)),
        issue_response(4, None),
        issue_response(6, T0),
        issue_response(42, T0),
    ]
    result = issue_first_response(issues, responses, SINCE, UNTIL)
    assert result.sample_size == 4
    assert result.count == 3
    assert result.pending == 1
    assert result.median_hours == pytest.approx(2.0)
    assert result.p90_hours == pytest.approx(8.4)


def test_first_response_p90_ten_values() -> None:
    # Responses after 1..10 h: median 5.5, p90 pos 8.1 -> 9 + 0.1 = 9.1.
    issues = [issue(n, T0) for n in range(1, 11)]
    responses = [issue_response(n, T0 + _h(n)) for n in range(1, 11)]
    result = issue_first_response(issues, responses, SINCE, UNTIL)
    assert result.median_hours == pytest.approx(5.5)
    assert result.p90_hours == pytest.approx(9.1)


def test_first_response_created_at_window_edges() -> None:
    # Created exactly at since (1 h) and exactly at until (3 h) -> counted;
    # 1 s before since -> excluded. median of [1, 3] = 2.0.
    issues = [issue(1, SINCE), issue(2, UNTIL), issue(3, SINCE - ONE_S)]
    responses = [
        issue_response(1, SINCE + _h(1)),
        issue_response(2, UNTIL + _h(3)),
        issue_response(3, SINCE + _h(1)),
    ]
    result = issue_first_response(issues, responses, SINCE, UNTIL)
    assert (result.sample_size, result.count) == (2, 2)
    assert result.median_hours == pytest.approx(2.0)


def test_first_response_non_utc_offset() -> None:
    # Issue created 13:00 +03:00 (= 10:00 UTC), response 11:00 UTC -> 1.0 h.
    istanbul = timezone(timedelta(hours=3))
    created = datetime(2024, 2, 1, 13, 0, tzinfo=istanbul)
    result = issue_first_response(
        [issue(1, created)], [issue_response(1, dt(2024, 2, 1, 11))], SINCE, UNTIL
    )
    assert result.median_hours == pytest.approx(1.0)


def test_first_response_excludes_bot_authors() -> None:
    # #2 / #3 opened by bots are ignored; #4 (deleted author, None) counts.
    # durations [2, 6] -> median 4.0.
    issues = [
        issue(1, T0),
        issue(2, T0, author="github-actions[bot]", bot=True),
        issue(3, T0, author="renovate", bot=True),
        issue(4, T0, author=None),
    ]
    responses = [
        issue_response(1, T0 + _h(2)),
        issue_response(2, T0 + _h(100)),
        issue_response(3, None),
        issue_response(4, T0 + _h(6)),
    ]
    result = issue_first_response(issues, responses, SINCE, UNTIL)
    assert (result.sample_size, result.count, result.pending, result.unanswered_closed) == (
        2,
        2,
        0,
        0,
    )
    assert result.median_hours == pytest.approx(4.0)


def test_first_response_unanswered_closed_is_not_pending() -> None:
    # #1 answered (3 h); #2, #3 open & unanswered -> pending 2;
    # #4 closed without a reply -> unanswered_closed 1.
    issues = [
        issue(1, T0, closed=T0 + _h(10)),
        issue(2, T0),
        issue(3, T0),
        issue(4, T0, closed=T0 + _h(1)),
    ]
    responses = [
        issue_response(1, T0 + _h(3)),
        issue_response(2, None),
        issue_response(3, None),
        issue_response(4, None),
    ]
    result = issue_first_response(issues, responses, SINCE, UNTIL)
    assert (result.count, result.pending, result.unanswered_closed) == (1, 2, 1)
    assert result.sample_size == result.count + result.pending + result.unanswered_closed == 4
    assert result.median_hours == pytest.approx(3.0)


# --- issue_ratio ---------------------------------------------------------------------------


def test_issue_ratio_no_issues() -> None:
    result = issue_ratio([], SINCE, UNTIL)
    assert (result.opened, result.closed, result.still_open) == (0, 0, 0)
    assert result.close_rate is None


def test_issue_ratio_hand_computed() -> None:
    # #1 opened + closed in window       -> opened, closed
    # #2 opened in window, still open    -> opened, still_open
    # #3 opened before, closed in window -> closed
    # #4 opened before, still open       -> nothing
    # #5 opened in window, still open    -> opened, still_open
    # opened 3, closed 2, still_open 2, close_rate 2/3.
    issues = [
        issue(1, T0, closed=T0 + _h(1)),
        issue(2, T0),
        issue(3, BEFORE, closed=T0),
        issue(4, BEFORE),
        issue(5, T0),
    ]
    result = issue_ratio(issues, SINCE, UNTIL)
    assert (result.opened, result.closed, result.still_open) == (3, 2, 2)
    assert result.close_rate == pytest.approx(2 / 3)


def test_issue_ratio_window_edges() -> None:
    # #1 created exactly at since, closed exactly at until -> opened + closed.
    # #2 created 1 s after until -> nothing. #3 closed 1 s before since -> nothing.
    issues = [
        issue(1, SINCE, closed=UNTIL),
        issue(2, UNTIL + ONE_S),
        issue(3, BEFORE, closed=SINCE - ONE_S),
    ]
    result = issue_ratio(issues, SINCE, UNTIL)
    assert (result.opened, result.closed, result.still_open) == (1, 1, 0)
    assert result.close_rate == pytest.approx(1.0)


def test_issue_ratio_closed_after_until_is_not_still_open() -> None:
    # Opened in window, closed after `until` (state "closed"): opened 1, closed 0,
    # still_open 0 (still_open follows the current state) -> close_rate 0.0.
    result = issue_ratio([issue(1, T0, closed=UNTIL + _h(1))], SINCE, UNTIL)
    assert (result.opened, result.closed, result.still_open) == (1, 0, 0)
    assert result.close_rate == pytest.approx(0.0)


def test_issue_ratio_only_backlog_closed() -> None:
    # Nothing opened, one old issue closed -> opened 0 -> close_rate None.
    result = issue_ratio([issue(1, BEFORE, closed=T0)], SINCE, UNTIL)
    assert (result.opened, result.closed) == (0, 1)
    assert result.close_rate is None


def test_issue_ratio_can_exceed_one() -> None:
    # 1 opened, 2 closed (one from the backlog) -> close_rate 2.0.
    issues = [issue(1, T0, closed=T0 + _h(1)), issue(2, BEFORE, closed=T0)]
    assert issue_ratio(issues, SINCE, UNTIL).close_rate == pytest.approx(2.0)


def test_issue_ratio_excludes_bot_authors() -> None:
    # Bots (type "Bot" or a "[bot]" login suffix) are ignored in every counter:
    # #2 opened + still open, #3 opened + closed, #4 backlog closed in the window.
    # #1 (human) and #5 (deleted author, None) count -> opened 2, closed 1, still_open 1.
    issues = [
        issue(1, T0, closed=T0 + _h(1)),
        issue(2, T0, author="github-actions[bot]", bot=True),
        issue(3, T0, closed=T0 + _h(1), author="renovate", bot=True),
        issue(4, BEFORE, closed=T0, author="stale[bot]", bot=True),
        issue(5, T0, author=None),
    ]
    result = issue_ratio(issues, SINCE, UNTIL)
    assert (result.opened, result.closed, result.still_open) == (2, 1, 1)
    assert result.close_rate == pytest.approx(0.5)


def test_issue_ratio_non_utc_offset() -> None:
    # Created 2024-01-01 01:00 +03:00 == 2023-12-31 22:00 UTC -> before since, not opened.
    istanbul = timezone(timedelta(hours=3))
    result = issue_ratio([issue(1, datetime(2024, 1, 1, 1, 0, tzinfo=istanbul))], SINCE, UNTIL)
    assert result.opened == 0
