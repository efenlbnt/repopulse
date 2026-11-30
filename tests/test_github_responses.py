"""Tests for the PR-review / issue-first-response sample (all HTTP mocked with respx).

Scenario: fictional repo ``acme/rocket`` (see ``tests/fixtures/github/README.md``).
``reviews_pr42.json``: PR #42 by alice; reviews by alice (author), a bot, carol (PENDING,
no ``submitted_at``), bob (first valid, 11-26 12:00) and dave.
``issue_comments_issue43.json``: issue #43 by dave; comments by dave (author), a bot,
carol (first valid, 11-28 08:10) and alice.
"""

import logging
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx

from repopulse.github import GitHubClient, GitHubError
from repopulse.github.responses import MAX_RESPONSE_PAGES, most_recent
from repopulse.models import Issue, IssueResponse, PullRequest, PullRequestResponse, User
from tests.fixtures import link_header, load_github_fixture
from tests.fixtures.github_api import FIXED_NOW, fixed_clock, mock_github

API = "https://api.github.com"
OWNER, REPO = "acme", "rocket"
PREFIX = f"/repos/{OWNER}/{REPO}"
BASE = datetime(2026, 11, 1, tzinfo=UTC)


def make_pr(
    number: int,
    *,
    author: str | None = "alice",
    day: int = 0,
    draft: bool = False,
    author_type: str = "User",
) -> PullRequest:
    return PullRequest(
        number=number,
        title=f"PR {number}",
        author=User(login=author, type=author_type) if author else None,
        state="open",
        draft=draft,
        created_at=BASE + timedelta(days=day),
        closed_at=None,
        merged_at=None,
    )


def make_issue(
    number: int,
    *,
    author: str = "dave",
    day: int = 0,
    comments: int = 1,
    author_type: str = "User",
) -> Issue:
    return Issue(
        number=number,
        title=f"Issue {number}",
        author=User(login=author, type=author_type),
        state="open",
        created_at=BASE + timedelta(days=day),
        closed_at=None,
        comments=comments,
        labels=(),
    )


def review(login: str | None, submitted_at: str | None, user_type: str = "User") -> dict[str, Any]:
    user = None if login is None else {"login": login, "type": user_type}
    return {"user": user, "state": "COMMENTED", "submitted_at": submitted_at}


def comment(login: str, created_at: str, user_type: str = "User") -> dict[str, Any]:
    return {"user": {"login": login, "type": user_type}, "created_at": created_at}


def reviews_path(number: int) -> str:
    return f"{PREFIX}/pulls/{number}/reviews"


def comments_path(number: int) -> str:
    return f"{PREFIX}/issues/{number}/comments"


@pytest.fixture
def router() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=API, assert_all_called=False) as r:
        yield r


@pytest.fixture
async def client() -> AsyncIterator[GitHubClient]:
    async with GitHubClient(clock=fixed_clock) as c:
        yield c


# --------------------------------------------------------------------------- pull requests


async def test_pr_without_reviews_has_no_first_review(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    route = router.get(reviews_path(1)).mock(return_value=httpx.Response(200, json=[]))

    result = await client.fetch_pr_responses(OWNER, REPO, [make_pr(1)], since=BASE, sample_size=100)

    assert result == (PullRequestResponse(number=1, first_review_at=None),)
    assert route.calls.last.request.url.params["per_page"] == "100"


async def test_first_review_skips_author_bot_and_pending(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    router.get(reviews_path(42)).mock(
        return_value=httpx.Response(200, json=load_github_fixture("reviews_pr42"))
    )

    result = await client.fetch_pr_responses(
        OWNER, REPO, [make_pr(42, author="alice")], since=BASE, sample_size=100
    )

    assert result == (
        PullRequestResponse(number=42, first_review_at=datetime(2026, 11, 26, 12, tzinfo=UTC)),
    )


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (review("bob", "2026-11-02T10:00:00Z"), datetime(2026, 11, 2, 10, tzinfo=UTC)),
        (review("alice", "2026-11-02T10:00:00Z"), None),
        (review("renovate", "2026-11-02T10:00:00Z", user_type="Bot"), None),
        (review("helper[bot]", "2026-11-02T10:00:00Z"), None),
        (review("bob", None), None),
        (review(None, "2026-11-02T10:00:00+03:00"), datetime(2026, 11, 2, 7, tzinfo=UTC)),
    ],
    ids=["other-user", "author", "bot-type", "bot-suffix", "pending", "deleted-user"],
)
async def test_review_rules(
    router: respx.MockRouter,
    client: GitHubClient,
    item: dict[str, Any],
    expected: datetime | None,
) -> None:
    router.get(reviews_path(1)).mock(return_value=httpx.Response(200, json=[item]))

    (result,) = await client.fetch_pr_responses(
        OWNER, REPO, [make_pr(1)], since=BASE, sample_size=1
    )

    assert result.first_review_at == expected


async def test_pr_without_author_counts_any_human_review(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    router.get(reviews_path(1)).mock(
        return_value=httpx.Response(200, json=[review("alice", "2026-11-02T10:00:00Z")])
    )

    (result,) = await client.fetch_pr_responses(
        OWNER, REPO, [make_pr(1, author=None)], since=BASE, sample_size=1
    )

    assert result.first_review_at == datetime(2026, 11, 2, 10, tzinfo=UTC)


async def test_sample_selects_most_recent_prs(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    routes = {
        n: router.get(reviews_path(n)).mock(return_value=httpx.Response(200, json=[]))
        for n in (1, 2, 3)
    }
    prs = [make_pr(2, day=5), make_pr(1, day=1), make_pr(3, day=9)]

    result = await client.fetch_pr_responses(OWNER, REPO, prs, since=BASE, sample_size=2)

    assert [r.number for r in result] == [3, 2]  # newest first
    assert routes[1].call_count == 0  # the oldest PR is never requested
    assert routes[2].call_count == routes[3].call_count == 1


async def test_pr_sample_skips_bots_before_sampling(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    # Five newer bot PRs would fill a most-recent sample of 2 if bots were not filtered.
    bot_routes = [
        router.get(reviews_path(n)).mock(return_value=httpx.Response(200, json=[]))
        for n in range(10, 15)
    ]
    human_routes = [
        router.get(reviews_path(n)).mock(return_value=httpx.Response(200, json=[])) for n in (1, 2)
    ]
    bots = [
        make_pr(10, author="dependabot[bot]", day=10),
        make_pr(11, author="renovate", author_type="Bot", day=11),
        *(make_pr(n, author="dependabot[bot]", day=n) for n in (12, 13, 14)),
    ]
    prs = [*bots, make_pr(1, day=1), make_pr(2, author=None, day=2)]

    result = await client.fetch_pr_responses(OWNER, REPO, prs, since=BASE, sample_size=2)

    assert [r.number for r in result] == [2, 1]  # deleted author (None) is kept
    assert all(route.call_count == 0 for route in bot_routes)
    assert all(route.call_count == 1 for route in human_routes)


async def test_pr_sample_skips_drafts_and_prs_created_before_since(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    draft = router.get(reviews_path(3)).mock(return_value=httpx.Response(200, json=[]))
    early = router.get(reviews_path(1)).mock(return_value=httpx.Response(200, json=[]))
    at_since = router.get(reviews_path(2)).mock(return_value=httpx.Response(200, json=[]))
    prs = [make_pr(3, day=5, draft=True), make_pr(1, day=-1), make_pr(2, day=0)]

    result = await client.fetch_pr_responses(OWNER, REPO, prs, since=BASE, sample_size=10)

    assert result == (PullRequestResponse(number=2, first_review_at=None),)
    assert draft.call_count == early.call_count == 0
    assert at_since.call_count == 1


async def test_review_search_follows_pages_until_found(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    page2 = f"{API}{reviews_path(1)}?per_page=100&page=2"
    router.get(reviews_path(1), params={"page": "2"}).mock(
        return_value=httpx.Response(200, json=[review("bob", "2026-11-03T00:00:00Z")])
    )
    router.get(reviews_path(1)).mock(
        return_value=httpx.Response(
            200,
            json=[review("alice", "2026-11-02T00:00:00Z")],
            headers={"Link": link_header(page2)},
        )
    )

    (result,) = await client.fetch_pr_responses(
        OWNER, REPO, [make_pr(1)], since=BASE, sample_size=1
    )

    assert result.first_review_at == datetime(2026, 11, 3, tzinfo=UTC)
    assert len(router.calls) == 2


async def test_review_search_stops_after_page_limit(
    router: respx.MockRouter, client: GitHubClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="repopulse.github.client")

    def page(n: int) -> httpx.Response:
        next_url = f"{API}{reviews_path(1)}?per_page=100&page={n + 1}"
        return httpx.Response(
            200,
            json=[review("alice", "2026-11-02T00:00:00Z")],
            headers={"Link": link_header(next_url)},
        )

    late = router.get(reviews_path(1), params={"page": str(MAX_RESPONSE_PAGES + 1)}).mock(
        return_value=httpx.Response(200, json=[review("bob", "2026-11-05T00:00:00Z")])
    )
    for n in range(MAX_RESPONSE_PAGES, 1, -1):
        router.get(reviews_path(1), params={"page": str(n)}).mock(return_value=page(n))
    router.get(reviews_path(1)).mock(return_value=page(1))

    (result,) = await client.fetch_pr_responses(
        OWNER, REPO, [make_pr(1)], since=BASE, sample_size=1
    )

    assert result.first_review_at is None
    assert len(router.calls) == MAX_RESPONSE_PAGES
    assert late.call_count == 0
    assert f"No external response in first {MAX_RESPONSE_PAGES} pages" in caplog.text


async def test_deleted_pr_404_is_skipped(router: respx.MockRouter, client: GitHubClient) -> None:
    router.get(reviews_path(1)).mock(
        return_value=httpx.Response(404, json=load_github_fixture("not_found"))
    )
    router.get(reviews_path(2)).mock(return_value=httpx.Response(200, json=[]))

    result = await client.fetch_pr_responses(
        OWNER, REPO, [make_pr(1), make_pr(2, day=1)], since=BASE, sample_size=10
    )

    assert result == (PullRequestResponse(number=2, first_review_at=None),)


async def test_other_errors_propagate(router: respx.MockRouter, client: GitHubClient) -> None:
    router.get(reviews_path(1)).mock(return_value=httpx.Response(500))

    with pytest.raises(GitHubError) as exc_info:
        await client.fetch_pr_responses(OWNER, REPO, [make_pr(1)], since=BASE, sample_size=1)

    assert exc_info.value.status_code == 500


async def test_malformed_review_raises_github_error(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    router.get(reviews_path(1)).mock(
        return_value=httpx.Response(200, json=[review("bob", "not-a-date")])
    )

    with pytest.raises(GitHubError, match="Unexpected response"):
        await client.fetch_pr_responses(OWNER, REPO, [make_pr(1)], since=BASE, sample_size=1)


# --------------------------------------------------------------------------- issues


async def test_first_comment_skips_author_and_bot(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    router.get(comments_path(43)).mock(
        return_value=httpx.Response(200, json=load_github_fixture("issue_comments_issue43"))
    )

    result = await client.fetch_issue_responses(
        OWNER, REPO, [make_issue(43, author="dave", comments=4)], since=BASE, sample_size=100
    )

    assert result == (
        IssueResponse(number=43, first_response_at=datetime(2026, 11, 28, 8, 10, tzinfo=UTC)),
    )


async def test_issue_with_only_author_and_bot_comments_has_no_response(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    router.get(comments_path(5)).mock(
        return_value=httpx.Response(
            200,
            json=[
                comment("dave", "2026-11-02T00:00:00Z"),
                comment("stale", "2026-11-03T00:00:00Z", user_type="Bot"),
            ],
        )
    )

    (result,) = await client.fetch_issue_responses(
        OWNER, REPO, [make_issue(5, author="dave", comments=2)], since=BASE, sample_size=1
    )

    assert result == IssueResponse(number=5, first_response_at=None)


async def test_issue_without_comments_needs_no_request(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    result = await client.fetch_issue_responses(
        OWNER, REPO, [make_issue(7, comments=0)], since=BASE, sample_size=1
    )

    assert result == (IssueResponse(number=7, first_response_at=None),)
    assert len(router.calls) == 0


async def test_issue_sample_selects_most_recent_and_skips_404(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    oldest = router.get(comments_path(1)).mock(return_value=httpx.Response(200, json=[]))
    router.get(comments_path(2)).mock(
        return_value=httpx.Response(404, json=load_github_fixture("not_found"))
    )
    router.get(comments_path(3)).mock(
        return_value=httpx.Response(200, json=[comment("bob", "2026-11-12T00:00:00Z")])
    )
    issues = [make_issue(1, day=1), make_issue(2, day=2), make_issue(3, day=3)]

    result = await client.fetch_issue_responses(OWNER, REPO, issues, since=BASE, sample_size=2)

    assert result == (
        IssueResponse(number=3, first_response_at=datetime(2026, 11, 12, tzinfo=UTC)),
    )
    assert oldest.call_count == 0


async def test_issue_sample_skips_bots_and_issues_created_before_since(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    bot = router.get(comments_path(9)).mock(return_value=httpx.Response(200, json=[]))
    early = router.get(comments_path(1)).mock(return_value=httpx.Response(200, json=[]))
    human = router.get(comments_path(2)).mock(return_value=httpx.Response(200, json=[]))
    issues = [
        make_issue(9, author="github-actions[bot]", day=9),
        make_issue(1, day=-1),
        make_issue(2, day=2),
    ]

    result = await client.fetch_issue_responses(OWNER, REPO, issues, since=BASE, sample_size=1)

    assert result == (IssueResponse(number=2, first_response_at=None),)
    assert bot.call_count == early.call_count == 0
    assert human.call_count == 1


# --------------------------------------------------------------------------- sampling


async def test_sample_size_zero_makes_no_requests(
    router: respx.MockRouter, client: GitHubClient
) -> None:
    prs = await client.fetch_pr_responses(OWNER, REPO, [make_pr(1)], since=BASE, sample_size=0)
    issues = await client.fetch_issue_responses(
        OWNER, REPO, [make_issue(1)], since=BASE, sample_size=0
    )

    assert prs == ()
    assert issues == ()
    assert len(router.calls) == 0


async def test_negative_sample_size_is_rejected(client: GitHubClient) -> None:
    with pytest.raises(ValueError, match="sample_size"):
        await client.fetch_pr_responses(OWNER, REPO, [], since=BASE, sample_size=-1)
    with pytest.raises(ValueError, match="sample_size"):
        await client.fetch_snapshot(OWNER, REPO, response_sample_size=-1)


def test_most_recent_breaks_ties_by_number() -> None:
    prs = [make_pr(1), make_pr(3), make_pr(2)]

    assert [pr.number for pr in most_recent(prs, 2)] == [3, 2]


# --------------------------------------------------------------------------- fetch_snapshot


async def test_fetch_snapshot_fills_response_samples(respx_mock: respx.MockRouter) -> None:
    routes = mock_github(respx_mock)
    routes["/pulls/42/reviews"].mock(
        return_value=httpx.Response(200, json=load_github_fixture("reviews_pr42"))
    )
    routes["/issues/43/comments"].mock(
        return_value=httpx.Response(200, json=load_github_fixture("issue_comments_issue43"))
    )

    async with GitHubClient(clock=fixed_clock) as client:
        snapshot = await client.fetch_snapshot(OWNER, REPO, since_days=90)

    assert snapshot.fetched_at == FIXED_NOW
    assert snapshot.response_sample_size == 100
    assert snapshot.pr_responses == (
        PullRequestResponse(number=42, first_review_at=datetime(2026, 11, 26, 12, tzinfo=UTC)),
        PullRequestResponse(number=41, first_review_at=None),
    )  # #40 is a draft: not sampled
    assert snapshot.issue_responses == (
        IssueResponse(number=43, first_response_at=datetime(2026, 11, 28, 8, 10, tzinfo=UTC)),
        IssueResponse(number=39, first_response_at=None),
        IssueResponse(number=36, first_response_at=None),  # 0 comments: no request
    )  # #30 was created before ``since``: not sampled


@pytest.mark.respx(assert_all_called=False)  # the sampled routes are intentionally unused
async def test_fetch_snapshot_with_sample_size_zero_skips_response_requests(
    respx_mock: respx.MockRouter,
) -> None:
    routes = mock_github(respx_mock)

    async with GitHubClient(clock=fixed_clock) as client:
        snapshot = await client.fetch_snapshot(OWNER, REPO, response_sample_size=0)

    assert snapshot.response_sample_size == 0
    assert snapshot.pr_responses == ()
    assert snapshot.issue_responses == ()
    sampled = [route for key, route in routes.items() if key.endswith(("reviews", "comments"))]
    assert len(sampled) == 4
    assert all(route.call_count == 0 for route in sampled)
