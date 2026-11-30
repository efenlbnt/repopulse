"""Tests for ``active_contributors``, ``bus_factor`` and ``new_contributor_ratio``."""

from datetime import datetime, timedelta, timezone

import pytest

from repopulse.metrics import active_contributors, bus_factor, new_contributor_ratio
from repopulse.models import Commit
from tests.metrics_factories import commit, contributor, dt

SINCE = dt(2024, 1, 1)
UNTIL = dt(2024, 3, 31)
INSIDE = dt(2024, 2, 1)
BEFORE = dt(2023, 12, 1)
ONE_S = timedelta(seconds=1)


def _many(author: str, n: int, at: datetime = INSIDE) -> list[Commit]:
    return [commit(author, at) for _ in range(n)]


# --- active_contributors -------------------------------------------------------------------


def test_active_contributors_empty_repo() -> None:
    result = active_contributors([], SINCE, UNTIL)
    assert result.count == 0
    assert result.logins == ()


def test_active_contributors_single_contributor() -> None:
    # Three commits by one person -> one active contributor.
    result = active_contributors(_many("alice", 3), SINCE, UNTIL)
    assert result.count == 1
    assert result.logins == ("alice",)


def test_active_contributors_sorted_by_commits_then_alphabetically() -> None:
    # bob 3 > carol 2 == alice 2 -> bob first, then the tie broken alphabetically.
    commits = _many("carol", 2) + _many("bob", 3) + _many("alice", 2)
    result = active_contributors(commits, SINCE, UNTIL)
    assert result.count == 3
    assert result.logins == ("bob", "alice", "carol")


def test_active_contributors_excludes_bots() -> None:
    # Bot by type ("Bot") and bot by "[bot]" login suffix are both excluded -> only alice.
    commits = [
        commit("alice", INSIDE),
        commit("github-actions", INSIDE, bot=True),
        commit("renovate[bot]", INSIDE),  # type "User" but [bot] suffix
    ]
    result = active_contributors(commits, SINCE, UNTIL)
    assert result.logins == ("alice",)
    assert result.count == 1


def test_active_contributors_window_edges_inclusive() -> None:
    # at_since and at_until are inside (inclusive); early/late are 1 s outside.
    commits = [
        commit("at_since", SINCE),
        commit("at_until", UNTIL),
        commit("early", SINCE - ONE_S),
        commit("late", UNTIL + ONE_S),
    ]
    result = active_contributors(commits, SINCE, UNTIL)
    assert result.count == 2
    assert set(result.logins) == {"at_since", "at_until"}


def test_active_contributors_unlinked_emails_are_case_insensitive() -> None:
    # No GitHub account linked: identity = lower-cased e-mail, so these two are one person.
    commits = [
        commit(None, INSIDE, email="Dev@Example.com"),
        commit(None, INSIDE, email="dev@example.com"),
    ]
    result = active_contributors(commits, SINCE, UNTIL)
    assert result.count == 1
    assert result.logins == ("dev@example.com",)


def test_active_contributors_non_utc_offset() -> None:
    # 2024-01-01 02:00 +03:00 == 2023-12-31 23:00 UTC -> before `since`, excluded.
    istanbul = timezone(timedelta(hours=3))
    commits = [commit("alice", datetime(2024, 1, 1, 2, 0, tzinfo=istanbul)), commit("bob")]
    assert active_contributors(commits, SINCE, UNTIL).logins == ("bob",)


# --- bus_factor ----------------------------------------------------------------------------


def test_bus_factor_empty_repo() -> None:
    result = bus_factor([])
    assert result.value == 0
    assert result.total_commits == 0
    assert result.top_authors == ()


def test_bus_factor_single_contributor() -> None:
    # alice has 3/3 = 100% -> value 1.
    result = bus_factor(_many("alice", 3))
    assert result.value == 1
    assert result.total_commits == 3
    assert len(result.top_authors) == 1
    top = result.top_authors[0]
    assert (top.author, top.commits) == ("alice", 3)
    assert top.share == pytest.approx(1.0)


def test_bus_factor_threshold_exactly_half_is_enough() -> None:
    # alice 2, bob 1, carol 1 -> alice 2/4 = 0.50 >= 0.5 -> value 1.
    result = bus_factor(_many("alice", 2) + _many("bob", 1) + _many("carol", 1))
    assert result.value == 1
    assert result.total_commits == 4
    assert [a.author for a in result.top_authors] == ["alice"]
    assert result.top_authors[0].share == pytest.approx(0.5)


def test_bus_factor_needs_two_when_top_is_below_half() -> None:
    # alice 4, bob 3, dave 2, carol 1 (total 10): 0.4 < 0.5, 0.4 + 0.3 = 0.7 >= 0.5 -> value 2.
    commits = _many("dave", 2) + _many("alice", 4) + _many("carol", 1) + _many("bob", 3)
    result = bus_factor(commits)
    assert result.value == 2
    assert result.total_commits == 10
    assert [(a.author, a.commits) for a in result.top_authors] == [("alice", 4), ("bob", 3)]
    assert [a.share for a in result.top_authors] == [pytest.approx(0.4), pytest.approx(0.3)]


def test_bus_factor_tie_broken_alphabetically() -> None:
    # Assumption: same ordering as active_contributors (commits desc, then login asc).
    # alice 4, carol 3, bob 3 (total 10): 0.4 -> +0.3 = 0.7 -> value 2; bob wins the tie.
    commits = _many("alice", 4) + _many("carol", 3) + _many("bob", 3)
    result = bus_factor(commits)
    assert result.value == 2
    assert [a.author for a in result.top_authors] == ["alice", "bob"]


def test_bus_factor_custom_threshold() -> None:
    # alice 5, bob 3, carol 2 (total 10): 0.5, 0.8 -> threshold 0.8 reached with 2 people.
    commits = _many("alice", 5) + _many("bob", 3) + _many("carol", 2)
    assert bus_factor(commits, threshold=0.8).value == 2
    # 0.81 needs everyone: 0.5, 0.8, 1.0 -> 3.
    assert bus_factor(commits, threshold=0.81).value == 3


@pytest.mark.parametrize("threshold", [0.0, -0.1, 1.01])
def test_bus_factor_rejects_threshold_outside_unit_interval(threshold: float) -> None:
    # Implementation guard (not in the T1 contract): threshold must be in (0, 1].
    with pytest.raises(ValueError, match="threshold"):
        bus_factor(_many("alice", 1), threshold=threshold)


def test_bus_factor_threshold_one_needs_everyone() -> None:
    # threshold 1.0: alice 2, bob 1 -> 2/3, then 3/3 = 1.0 -> value 2.
    assert bus_factor(_many("alice", 2) + _many("bob", 1), threshold=1.0).value == 2


def test_bus_factor_excludes_bots() -> None:
    # 5 bot commits are ignored; alice 1, bob 1 (total 2): alice 0.5 -> value 1.
    commits = _many("alice", 1) + _many("bob", 1) + [commit("dependabot[bot]") for _ in range(5)]
    result = bus_factor(commits)
    assert result.value == 1
    assert result.total_commits == 2
    assert result.top_authors[0].author == "alice"


def test_bus_factor_only_bots_is_like_empty() -> None:
    result = bus_factor([commit("ci", bot=True), commit("renovate[bot]")])
    assert result.value == 0
    assert result.total_commits == 0
    assert result.top_authors == ()


def test_bus_factor_merges_unlinked_emails_case_insensitively() -> None:
    # "Dev@X.io" and "dev@x.io" are the same person -> 2 of 3 commits (0.667) -> value 1.
    commits = [
        commit(None, email="Dev@X.io"),
        commit(None, email="dev@x.io"),
        commit("alice"),
    ]
    result = bus_factor(commits)
    assert result.value == 1
    top = result.top_authors[0]
    assert (top.author, top.commits) == ("dev@x.io", 2)
    assert top.share == pytest.approx(2 / 3)


# --- new_contributor_ratio -----------------------------------------------------------------


def test_new_contributors_basic() -> None:
    # In window: alice 3 commits (lifetime 3 -> 3 <= 3 -> new),
    #            bob 2 commits (lifetime 10 -> not new),
    #            carol 1 commit (not in contributors list -> not new, but active).
    # Excluded from active: unlinked e-mail author, bot.
    # active = 3, new = 1, ratio = 1/3.
    commits = [
        *_many("alice", 3),
        *_many("bob", 2),
        commit("carol"),
        commit(None, email="ghost@example.com"),
        commit("dependabot[bot]", bot=True),
    ]
    contributors = [
        contributor("alice", 3),
        contributor("bob", 10),
        contributor("dependabot[bot]", 1, bot=True),
    ]
    result = new_contributor_ratio(commits, contributors, SINCE, UNTIL)
    assert result.new == 1
    assert result.active == 3
    assert result.ratio == pytest.approx(1 / 3)
    assert result.logins == ("alice",)


def test_new_contributors_only_counts_commits_inside_window() -> None:
    # alice: 2 commits inside + 1 before; lifetime 3 -> 3 <= 2 is false -> not new.
    # bob: 1 commit inside, lifetime 1 -> new. active 2, ratio 1/2.
    commits = [*_many("alice", 2), commit("alice", BEFORE), commit("bob")]
    contributors = [contributor("alice", 3), contributor("bob", 1)]
    result = new_contributor_ratio(commits, contributors, SINCE, UNTIL)
    assert result.new == 1
    assert result.active == 2
    assert result.ratio == pytest.approx(0.5)
    assert result.logins == ("bob",)


def test_new_contributors_stale_lifetime_count_still_new() -> None:
    # contributions (1) < in-window commits (2), e.g. a lagging contributors list -> new.
    result = new_contributor_ratio(_many("alice", 2), [contributor("alice", 1)], SINCE, UNTIL)
    assert result.new == 1
    assert result.ratio == pytest.approx(1.0)


def test_new_contributors_window_edges() -> None:
    # Commits exactly at since/until count (2 in window, lifetime 2 -> new);
    # bob's only commit is 1 s after until -> not active.
    commits = [commit("alice", SINCE), commit("alice", UNTIL), commit("bob", UNTIL + ONE_S)]
    contributors = [contributor("alice", 2), contributor("bob", 1)]
    result = new_contributor_ratio(commits, contributors, SINCE, UNTIL)
    assert (result.new, result.active) == (1, 1)
    assert set(result.logins) == {"alice"}


def test_new_contributors_empty_repo() -> None:
    result = new_contributor_ratio([], [], SINCE, UNTIL)
    assert (result.new, result.active, result.ratio, result.logins) == (0, 0, None, ())


def test_new_contributors_no_contributors_list() -> None:
    # Contributors endpoint unavailable: active still counted (2), new 0, ratio None.
    result = new_contributor_ratio([commit("alice"), commit("bob")], [], SINCE, UNTIL)
    assert result.new == 0
    assert result.active == 2
    assert result.ratio is None
    assert result.logins == ()


def test_new_contributors_only_unlinked_authors() -> None:
    # Login-less authors are not counted as active -> active 0 -> ratio None.
    result = new_contributor_ratio(
        [commit(None, email="a@x.io")], [contributor("alice", 1)], SINCE, UNTIL
    )
    assert (result.new, result.active, result.ratio) == (0, 0, None)


def test_new_contributors_single_new_contributor() -> None:
    # One person, first commit ever in the window -> new 1 / active 1 = 1.0.
    result = new_contributor_ratio([commit("alice")], [contributor("alice", 1)], SINCE, UNTIL)
    assert (result.new, result.active) == (1, 1)
    assert result.ratio == pytest.approx(1.0)
    assert result.logins == ("alice",)
