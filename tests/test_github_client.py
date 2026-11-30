"""Tests for :mod:`repopulse.github.client` (all HTTP is mocked with respx / fake transports).

Scenario: fictional repo ``acme/rocket`` (see ``tests/fixtures/github/README.md``) with
``since = 2026-09-01T00:00:00Z`` and ``now = 2026-11-30T00:00:00Z``.
"""

import asyncio
import hashlib
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
import respx

from repopulse import __version__
from repopulse.cache.base import CachedResponse
from repopulse.cache.sqlite import MEMORY, SqliteCache
from repopulse.config import Settings
from repopulse.github import (
    AuthenticationError,
    GitHubClient,
    GitHubError,
    RateLimited,
    RepoNotFound,
)
from repopulse.github import client as client_module
from repopulse.github.client import parse_next_link
from tests.fixtures import link_header, load_github_fixture

API = "https://api.github.com"
OWNER, REPO = "acme", "rocket"
PREFIX = f"/repos/{OWNER}/{REPO}"
SINCE = datetime(2026, 9, 1, tzinfo=UTC)
NOW = datetime(2026, 11, 30, tzinfo=UTC)
TOKEN = "ghp_SuperSecretTestToken123"  # noqa: S105 - fake token for leak checks


# --------------------------------------------------------------------------- helpers


class FakeSleep:
    """Async sleep replacement that records requested durations without sleeping."""

    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


class DictCache:
    """Minimal in-memory ``ResponseCache`` that exposes its entries for assertions."""

    def __init__(self) -> None:
        self.entries: dict[str, CachedResponse] = {}

    def get(self, url: str) -> CachedResponse | None:
        return self.entries.get(url)

    def put(self, entry: CachedResponse) -> None:
        self.entries[entry.url] = entry

    def clear(self) -> None:
        self.entries.clear()

    def close(self) -> None:
        return None


class MutableClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def page_url(path: str, page: int) -> str:
    return f"{API}{PREFIX}/{path}?per_page=100&page={page}"


def json_response(
    name_or_data: str | Any, *, status: int = 200, headers: dict[str, str] | None = None
) -> httpx.Response:
    data = load_github_fixture(name_or_data) if isinstance(name_or_data, str) else name_or_data
    return httpx.Response(status, json=data, headers=headers)


def rate_headers(remaining: int, reset: datetime, limit: int = 5000) -> dict[str, str]:
    return {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Reset": str(int(reset.timestamp())),
        "X-RateLimit-Resource": "core",
    }


def make_client(**kwargs: Any) -> GitHubClient:
    kwargs.setdefault("clock", lambda: NOW)
    kwargs.setdefault("sleep", FakeSleep())
    return GitHubClient(**kwargs)


@pytest.fixture
def mock_api() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=API, assert_all_called=False) as router:
        yield router


@pytest.fixture
async def client() -> AsyncIterator[GitHubClient]:
    async with make_client() as c:
        yield c


def register_repo_routes(router: respx.MockRouter) -> dict[str, respx.Route]:
    """Register every endpoint of the full ``acme/rocket`` scenario.

    Routes with ``page=N`` params are registered before the first-page route so they win
    (respx matches in registration order and the first-page route matches any query).
    """
    routes: dict[str, respx.Route] = {}
    routes["repo"] = router.get(PREFIX).mock(return_value=json_response("repo"))

    routes["commits_p2"] = router.get(f"{PREFIX}/commits", params={"page": "2"}).mock(
        return_value=json_response("commits_page2")
    )
    routes["commits_p1"] = router.get(f"{PREFIX}/commits").mock(
        return_value=json_response(
            "commits_page1",
            headers={"Link": link_header(page_url("commits", 2), page_url("commits", 2))},
        )
    )

    routes["pulls_p3"] = router.get(f"{PREFIX}/pulls", params={"page": "3"}).mock(
        return_value=json_response([])
    )
    routes["pulls_p2"] = router.get(f"{PREFIX}/pulls", params={"page": "2"}).mock(
        return_value=json_response(
            "pulls_page2",
            headers={"Link": link_header(page_url("pulls", 3), page_url("pulls", 3))},
        )
    )
    routes["pulls_p1"] = router.get(f"{PREFIX}/pulls").mock(
        return_value=json_response(
            "pulls_page1",
            headers={"Link": link_header(page_url("pulls", 2), page_url("pulls", 3))},
        )
    )

    routes["issues"] = router.get(f"{PREFIX}/issues").mock(return_value=json_response("issues"))
    routes["contributors"] = router.get(f"{PREFIX}/contributors").mock(
        return_value=json_response("contributors")
    )

    routes["releases_p2"] = router.get(f"{PREFIX}/releases", params={"page": "2"}).mock(
        return_value=json_response([])
    )
    routes["releases_p1"] = router.get(f"{PREFIX}/releases").mock(
        return_value=json_response(
            "releases", headers={"Link": link_header(page_url("releases", 2))}
        )
    )

    # Review / comment lists for the response sample (eligible: PRs #42, #41; issues #43, #39).
    routes["reviews"] = router.get(path__regex=rf"^{PREFIX}/pulls/\d+/reviews$").mock(
        return_value=json_response([])
    )
    routes["comments"] = router.get(path__regex=rf"^{PREFIX}/issues/\d+/comments$").mock(
        return_value=json_response([])
    )
    return routes


# --------------------------------------------------------------------------- headers / auth


async def test_default_headers_without_token(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    route = mock_api.get(PREFIX).mock(return_value=json_response("repo"))

    await client.get_repo(OWNER, REPO)

    headers = route.calls.last.request.headers
    assert headers["Accept"] == "application/vnd.github+json"
    assert headers["X-GitHub-Api-Version"] == "2022-11-28"
    assert headers["User-Agent"] == f"repopulse/{__version__}"
    assert "Authorization" not in headers


async def test_token_is_sent_as_bearer_but_never_exposed(mock_api: respx.MockRouter) -> None:
    route = mock_api.get(PREFIX).mock(return_value=json_response("repo"))
    mock_api.get(f"{PREFIX}/commits").mock(return_value=httpx.Response(401))
    mock_api.get(f"{PREFIX}/releases").mock(return_value=httpx.Response(500, text="boom"))

    async with make_client(token=TOKEN) as client:
        await client.get_repo(OWNER, REPO)
        with pytest.raises(AuthenticationError) as auth_exc:
            await client.list_commits(OWNER, REPO, SINCE)
        with pytest.raises(GitHubError) as server_exc:
            await client.list_releases(OWNER, REPO, SINCE)

        assert route.calls.last.request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert TOKEN not in repr(client)
        assert TOKEN not in str(auth_exc.value)
        assert TOKEN not in str(server_exc.value)


async def test_from_settings_uses_token_and_api_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    monkeypatch.setenv("REPOPULSE_GITHUB_API_URL", "https://ghe.example.com/api/v3")
    with respx.mock(base_url="https://ghe.example.com/api/v3") as router:
        route = router.get(PREFIX).mock(return_value=json_response("repo"))
        async with GitHubClient.from_settings(Settings(), clock=lambda: NOW) as client:
            repo = await client.get_repo(OWNER, REPO)

    assert repo.full_name == "acme/rocket"
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {TOKEN}"


async def test_from_settings_without_token_sends_no_authorization() -> None:
    with respx.mock(base_url=API) as router:
        route = router.get(PREFIX).mock(return_value=json_response("repo"))
        async with GitHubClient.from_settings(Settings()) as client:
            await client.get_repo(OWNER, REPO)

    assert "Authorization" not in route.calls.last.request.headers


async def test_custom_transport_is_used_and_closed() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return json_response("repo")

    transport = httpx.MockTransport(handler)
    async with make_client(transport=transport) as client:
        repo = await client.get_repo(OWNER, REPO)

    assert repo.full_name == "acme/rocket"
    assert [str(r.url) for r in seen] == [f"{API}{PREFIX}"]
    assert client._http.is_closed


# --------------------------------------------------------------------------- endpoints


async def test_get_repo_parses_metadata(mock_api: respx.MockRouter, client: GitHubClient) -> None:
    mock_api.get(PREFIX).mock(return_value=json_response("repo"))

    repo = await client.get_repo(OWNER, REPO)

    assert repo.full_name == "acme/rocket"
    assert repo.license_spdx_id == "MIT"
    assert repo.open_issues_count == 4


async def test_list_commits_follows_link_pagination(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    routes = register_repo_routes(mock_api)

    commits = await client.list_commits(OWNER, REPO, SINCE)

    assert len(commits) == 5
    assert routes["commits_p1"].call_count == 1
    assert routes["commits_p2"].call_count == 1
    first = routes["commits_p1"].calls.last.request.url
    assert first.params["since"] == "2026-09-01T00:00:00Z"
    assert first.params["per_page"] == "100"
    # The next page is requested exactly as given in the Link header.
    assert str(routes["commits_p2"].calls.last.request.url) == page_url("commits", 2)


async def test_list_commits_formats_non_utc_since_as_utc(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    route = mock_api.get(f"{PREFIX}/commits").mock(return_value=json_response([]))
    since = datetime(2026, 9, 1, 3, 0, tzinfo=timezone(timedelta(hours=3)))

    assert await client.list_commits(OWNER, REPO, since) == []
    assert route.calls.last.request.url.params["since"] == "2026-09-01T00:00:00Z"


async def test_list_commits_empty_repo_409_returns_empty_list(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    mock_api.get(f"{PREFIX}/commits").mock(return_value=json_response("empty_repo_409", status=409))

    assert await client.list_commits(OWNER, REPO, SINCE) == []


async def test_list_commits_other_errors_propagate(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    mock_api.get(f"{PREFIX}/commits").mock(return_value=json_response("not_found", status=404))

    with pytest.raises(RepoNotFound):
        await client.list_commits(OWNER, REPO, SINCE)


async def test_list_pull_requests_stops_at_first_pr_updated_before_since(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    routes = register_repo_routes(mock_api)

    prs = await client.list_pull_requests(OWNER, REPO, SINCE)

    assert [pr.number for pr in prs] == [42, 41, 40, 38, 37]
    assert routes["pulls_p3"].call_count == 0  # stopped at #35 on page 2
    params = routes["pulls_p1"].calls.last.request.url.params
    assert params["state"] == "all"
    assert params["sort"] == "updated"
    assert params["direction"] == "desc"
    assert params["per_page"] == "100"


async def test_list_pull_requests_drops_prs_without_event_in_window(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    # Updated inside the window, but created, closed and merged before it.
    pr = load_github_fixture("pulls_page2")[2] | {"updated_at": "2026-09-10T00:00:00Z"}
    mock_api.get(f"{PREFIX}/pulls").mock(return_value=json_response([pr]))

    assert await client.list_pull_requests(OWNER, REPO, SINCE) == []


async def test_list_issues_filters_prs_and_window(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    route = mock_api.get(f"{PREFIX}/issues").mock(return_value=json_response("issues"))

    issues = await client.list_issues(OWNER, REPO, SINCE)

    # #42/#41 are PRs; #30 was created before ``since`` but closed inside the window.
    assert [i.number for i in issues] == [43, 39, 36, 30]
    params = route.calls.last.request.url.params
    assert params["state"] == "all"
    assert params["since"] == "2026-09-01T00:00:00Z"


async def test_list_issues_drops_issue_created_and_closed_before_since(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    old = load_github_fixture("issues")[-1] | {"closed_at": "2026-08-20T00:00:00Z"}
    open_old = old | {"closed_at": None, "state": "open"}
    mock_api.get(f"{PREFIX}/issues").mock(return_value=json_response([old, open_old]))

    assert await client.list_issues(OWNER, REPO, SINCE) == []


async def test_list_releases_skips_drafts_and_stops_at_old_release(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    routes = register_repo_routes(mock_api)

    releases = await client.list_releases(OWNER, REPO, SINCE)

    assert [r.tag_name for r in releases] == ["v1.3.0-rc.1", "v1.2.0"]
    assert routes["releases_p2"].call_count == 0


async def test_list_releases_follows_pages_while_all_in_window(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    recent = load_github_fixture("releases")[:3]  # draft, rc.1, v1.2.0
    old = load_github_fixture("releases")[3:]  # v1.1.0
    mock_api.get(f"{PREFIX}/releases", params={"page": "2"}).mock(return_value=json_response(old))
    mock_api.get(f"{PREFIX}/releases").mock(
        return_value=json_response(recent, headers={"Link": link_header(page_url("releases", 2))})
    )

    releases = await client.list_releases(OWNER, REPO, SINCE)

    assert [r.tag_name for r in releases] == ["v1.3.0-rc.1", "v1.2.0"]


async def test_list_contributors_includes_bots(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    route = mock_api.get(f"{PREFIX}/contributors").mock(return_value=json_response("contributors"))

    contributors = await client.list_contributors(OWNER, REPO)

    assert [c.login for c in contributors] == ["alice", "bob", "dependabot[bot]", "carol", "dave"]
    assert any(c.is_bot for c in contributors)
    assert "anon" not in route.calls.last.request.url.params


async def test_list_contributors_too_large_returns_empty_list(
    mock_api: respx.MockRouter, client: GitHubClient, caplog: pytest.LogCaptureFixture
) -> None:
    body = {
        "message": "The history or contributor list is too large to list contributors for "
        "this repository via the API.",
    }
    mock_api.get(f"{PREFIX}/contributors").mock(return_value=json_response(body, status=403))

    assert await client.list_contributors(OWNER, REPO) == []
    assert "Contributor list unavailable" in caplog.text


async def test_list_contributors_rate_limited_still_raises(mock_api: respx.MockRouter) -> None:
    mock_api.get(f"{PREFIX}/contributors").mock(
        return_value=json_response(
            "rate_limited", status=403, headers=rate_headers(0, NOW + timedelta(hours=1))
        )
    )

    async with make_client() as client:
        with pytest.raises(RateLimited):
            await client.list_contributors(OWNER, REPO)


async def test_list_contributors_other_errors_propagate(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    mock_api.get(f"{PREFIX}/contributors").mock(return_value=httpx.Response(500))

    with pytest.raises(GitHubError) as exc_info:
        await client.list_contributors(OWNER, REPO)
    assert exc_info.value.status_code == 500


async def test_list_contributors_204_returns_empty_list_and_is_not_cached(
    mock_api: respx.MockRouter,
) -> None:
    mock_api.get(f"{PREFIX}/contributors").mock(return_value=httpx.Response(204))
    cache = DictCache()

    async with make_client(cache=cache) as client:
        assert await client.list_contributors(OWNER, REPO) == []
    assert cache.entries == {}


async def test_list_contributors_is_capped(
    mock_api: respx.MockRouter, client: GitHubClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_module, "MAX_CONTRIBUTORS", 4)
    people = load_github_fixture("contributors")  # 5 contributors
    page3 = mock_api.get(f"{PREFIX}/contributors", params={"page": "3"}).mock(
        return_value=json_response(people)
    )
    mock_api.get(f"{PREFIX}/contributors", params={"page": "2"}).mock(
        return_value=json_response(
            people[3:], headers={"Link": link_header(page_url("contributors", 3))}
        )
    )
    mock_api.get(f"{PREFIX}/contributors").mock(
        return_value=json_response(
            people[:3], headers={"Link": link_header(page_url("contributors", 2))}
        )
    )

    contributors = await client.list_contributors(OWNER, REPO)

    assert [c.login for c in contributors] == ["alice", "bob", "dependabot[bot]", "carol"]
    assert page3.call_count == 0


# --------------------------------------------------------------------------- errors


async def test_404_raises_repo_not_found(mock_api: respx.MockRouter, client: GitHubClient) -> None:
    mock_api.get(PREFIX).mock(return_value=json_response("not_found", status=404))

    with pytest.raises(RepoNotFound) as exc_info:
        await client.get_repo(OWNER, REPO)

    assert exc_info.value.owner == OWNER
    assert exc_info.value.repo == REPO
    assert exc_info.value.status_code == 404
    assert "acme/rocket" in str(exc_info.value)


async def test_404_without_repo_ref_is_generic_error(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    mock_api.get("/somewhere").mock(return_value=json_response("not_found", status=404))

    with pytest.raises(GitHubError) as exc_info:
        async for _ in client.iter_pages("/somewhere"):
            pass

    assert not isinstance(exc_info.value, RepoNotFound)
    assert exc_info.value.status_code == 404
    assert "Not Found" in str(exc_info.value)


async def test_401_raises_authentication_error(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    mock_api.get(PREFIX).mock(
        return_value=json_response({"message": "Bad credentials"}, status=401)
    )

    with pytest.raises(AuthenticationError) as exc_info:
        await client.get_repo(OWNER, REPO)
    assert exc_info.value.status_code == 401


@pytest.mark.parametrize(
    ("response", "fragment"),
    [
        (httpx.Response(500, json={"message": "Server Error"}), "(Server Error)"),
        (httpx.Response(502, text="<html>Bad Gateway</html>"), "HTTP 502"),
        (httpx.Response(422, json=[{"unexpected": "list"}]), "HTTP 422"),
    ],
    ids=["json-message", "non-json-body", "json-list-body"],
)
async def test_http_errors_raise_github_error(
    mock_api: respx.MockRouter, client: GitHubClient, response: httpx.Response, fragment: str
) -> None:
    mock_api.get(PREFIX).mock(return_value=response)

    with pytest.raises(GitHubError) as exc_info:
        await client.get_repo(OWNER, REPO)

    assert exc_info.value.status_code == response.status_code
    assert fragment in str(exc_info.value)
    assert f"{PREFIX}" in str(exc_info.value)


async def test_403_without_rate_limit_headers_is_not_retried(
    mock_api: respx.MockRouter,
) -> None:
    route = mock_api.get(PREFIX).mock(
        return_value=json_response({"message": "Resource not accessible"}, status=403)
    )
    sleep = FakeSleep()

    async with make_client(sleep=sleep) as client:
        with pytest.raises(GitHubError) as exc_info:
            await client.get_repo(OWNER, REPO)

    assert not isinstance(exc_info.value, RateLimited)
    assert exc_info.value.status_code == 403
    assert route.call_count == 1
    assert sleep.calls == []


async def test_network_error_becomes_github_error(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    mock_api.get(PREFIX).mock(side_effect=httpx.ConnectError("connection refused"))

    with pytest.raises(GitHubError) as exc_info:
        await client.get_repo(OWNER, REPO)

    assert exc_info.value.status_code is None
    assert "ConnectError" in str(exc_info.value)
    assert isinstance(exc_info.value.__cause__, httpx.ConnectError)


# --------------------------------------------------------------------------- rate limits


async def test_rate_limit_status_is_none_before_requests(client: GitHubClient) -> None:
    assert client.rate_limit is None


async def test_rate_limit_status_tracks_last_response(mock_api: respx.MockRouter) -> None:
    reset = datetime(2026, 11, 30, 1, 0, tzinfo=UTC)
    mock_api.get(PREFIX).mock(return_value=json_response("repo", headers=rate_headers(4987, reset)))

    async with make_client() as client:
        await client.get_repo(OWNER, REPO)
        status = client.rate_limit

    assert status is not None
    assert status.limit == 5000
    assert status.remaining == 4987
    assert status.reset_at == reset
    assert status.resource == "core"


async def test_rate_limit_status_without_limit_header(mock_api: respx.MockRouter) -> None:
    headers = rate_headers(10, NOW)
    del headers["X-RateLimit-Limit"]
    mock_api.get(PREFIX).mock(return_value=json_response("repo", headers=headers))

    async with make_client() as client:
        await client.get_repo(OWNER, REPO)
        assert client.rate_limit is not None
        assert client.rate_limit.limit is None


async def test_exhausted_rate_limit_waits_until_reset_then_retries(
    mock_api: respx.MockRouter,
) -> None:
    reset = NOW + timedelta(seconds=30)
    route = mock_api.get(PREFIX).mock(
        side_effect=[
            json_response("rate_limited", status=403, headers=rate_headers(0, reset)),
            json_response("repo", headers=rate_headers(4999, reset + timedelta(hours=1))),
        ]
    )
    sleep = FakeSleep()
    waits: list[tuple[float, str]] = []

    async with make_client(sleep=sleep, on_rate_limit_wait=lambda s, r: waits.append((s, r))) as c:
        repo = await c.get_repo(OWNER, REPO)
        assert c.rate_limit is not None
        assert c.rate_limit.remaining == 4999

    assert repo.full_name == "acme/rocket"
    assert route.call_count == 2
    assert sleep.calls == [31.0]  # until reset + 1 s margin
    assert len(waits) == 1
    assert waits[0][0] == 31.0
    assert "403" in waits[0][1]


async def test_exhausted_rate_limit_with_past_reset_waits_one_second(
    mock_api: respx.MockRouter,
) -> None:
    mock_api.get(PREFIX).mock(
        side_effect=[
            json_response("rate_limited", status=429, headers=rate_headers(0, NOW - timedelta(1))),
            json_response("repo"),
        ]
    )
    sleep = FakeSleep()

    async with make_client(sleep=sleep) as client:
        await client.get_repo(OWNER, REPO)

    assert sleep.calls == [1.0]


@pytest.mark.parametrize(
    ("status", "retry_after", "expected_wait"),
    [(403, "7", 7.0), (429, "7", 7.0), (429, "-5", 0.0), (429, "soon", 60.0)],
)
async def test_retry_after_is_honoured(
    mock_api: respx.MockRouter, status: int, retry_after: str, expected_wait: float
) -> None:
    route = mock_api.get(PREFIX).mock(
        side_effect=[
            json_response(
                {"message": "secondary rate limit"},
                status=status,
                headers={"Retry-After": retry_after},
            ),
            json_response("repo"),
        ]
    )
    sleep = FakeSleep()

    async with make_client(sleep=sleep) as client:
        await client.get_repo(OWNER, REPO)

    assert route.call_count == 2
    assert sleep.calls == [expected_wait]


async def test_429_without_headers_waits_default_secondary_period(
    mock_api: respx.MockRouter,
) -> None:
    mock_api.get(PREFIX).mock(side_effect=[httpx.Response(429), json_response("repo")])
    sleep = FakeSleep()

    async with make_client(sleep=sleep) as client:
        await client.get_repo(OWNER, REPO)

    assert sleep.calls == [60.0]


async def test_wait_longer_than_maximum_raises_without_sleeping(
    mock_api: respx.MockRouter,
) -> None:
    reset = NOW + timedelta(hours=1)
    route = mock_api.get(PREFIX).mock(
        return_value=json_response("rate_limited", status=403, headers=rate_headers(0, reset))
    )
    sleep = FakeSleep()

    async with make_client(sleep=sleep, max_rate_limit_wait_seconds=60.0) as client:
        with pytest.raises(RateLimited) as exc_info:
            await client.get_repo(OWNER, REPO)

    assert sleep.calls == []
    assert route.call_count == 1
    assert exc_info.value.status_code == 403
    assert exc_info.value.reset_at >= reset
    assert "01:00:" in str(exc_info.value)


async def test_gives_up_after_max_retries(mock_api: respx.MockRouter) -> None:
    route = mock_api.get(PREFIX).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "1"})
    )
    sleep = FakeSleep()

    async with make_client(sleep=sleep) as client:
        with pytest.raises(RateLimited) as exc_info:
            await client.get_repo(OWNER, REPO)

    assert route.call_count == client_module.MAX_RATE_LIMIT_RETRIES + 1
    assert sleep.calls == [1.0] * client_module.MAX_RATE_LIMIT_RETRIES
    assert exc_info.value.status_code == 429


# --------------------------------------------------------------------------- caching


async def test_fresh_cache_entry_is_served_without_network(mock_api: respx.MockRouter) -> None:
    routes = register_repo_routes(mock_api)
    cache = SqliteCache(MEMORY)
    try:
        async with make_client(cache=cache) as client:
            first = await client.fetch_snapshot(OWNER, REPO, SINCE)
            calls_after_first = len(mock_api.calls)
            second = await client.fetch_snapshot(OWNER, REPO, SINCE)
    finally:
        cache.close()

    # repo + 2 commits + 2 pulls + issues + contributors + release + 2 reviews + 2 comments
    assert calls_after_first == 12
    assert len(mock_api.calls) == calls_after_first
    assert routes["repo"].call_count == 1
    assert second == first


async def test_stale_entry_is_revalidated_with_etag_and_304_refreshes_it(
    mock_api: respx.MockRouter,
) -> None:
    route = mock_api.get(PREFIX).mock(
        side_effect=[
            json_response("repo", headers={"ETag": 'W/"abc123"'}),
            httpx.Response(304, headers={"ETag": 'W/"abc123"'}),
        ]
    )
    cache = DictCache()
    clock = MutableClock(NOW)

    async with make_client(cache=cache, clock=clock, cache_ttl_seconds=60) as client:
        first = await client.get_repo(OWNER, REPO)
        assert "If-None-Match" not in route.calls[0].request.headers

        clock.now = NOW + timedelta(minutes=5)
        second = await client.get_repo(OWNER, REPO)

    assert route.call_count == 2
    assert route.calls[1].request.headers["If-None-Match"] == 'W/"abc123"'
    assert second == first
    entry = cache.entries[f"anon:{API}{PREFIX}"]
    assert entry.fetched_at == NOW + timedelta(minutes=5)
    assert entry.etag == 'W/"abc123"'


async def test_stale_entry_replaced_on_200(mock_api: respx.MockRouter) -> None:
    updated_repo = load_github_fixture("repo") | {"stargazers_count": 999}
    route = mock_api.get(PREFIX).mock(
        side_effect=[
            json_response("repo", headers={"ETag": '"v1"'}),
            json_response(updated_repo, headers={"ETag": '"v2"'}),
        ]
    )
    cache = DictCache()
    clock = MutableClock(NOW)

    async with make_client(cache=cache, clock=clock, cache_ttl_seconds=60) as client:
        await client.get_repo(OWNER, REPO)
        clock.now = NOW + timedelta(hours=2)
        repo = await client.get_repo(OWNER, REPO)

    assert route.calls[1].request.headers["If-None-Match"] == '"v1"'
    assert repo.stargazers_count == 999
    entry = cache.entries[f"anon:{API}{PREFIX}"]
    assert entry.etag == '"v2"'
    assert entry.fetched_at == NOW + timedelta(hours=2)


async def test_stale_entry_without_etag_is_refetched_unconditionally(
    mock_api: respx.MockRouter,
) -> None:
    route = mock_api.get(PREFIX).mock(return_value=json_response("repo"))
    cache = DictCache()
    clock = MutableClock(NOW)

    async with make_client(cache=cache, clock=clock, cache_ttl_seconds=60) as client:
        await client.get_repo(OWNER, REPO)
        clock.now = NOW + timedelta(hours=1)
        await client.get_repo(OWNER, REPO)

    assert route.call_count == 2
    assert "If-None-Match" not in route.calls[1].request.headers


async def test_paginated_responses_are_cached_with_link_header(
    mock_api: respx.MockRouter,
) -> None:
    routes = register_repo_routes(mock_api)
    cache = DictCache()

    async with make_client(cache=cache) as client:
        first = await client.list_commits(OWNER, REPO, SINCE)
        second = await client.list_commits(OWNER, REPO, SINCE)

    assert second == first
    assert routes["commits_p1"].call_count == 1
    assert routes["commits_p2"].call_count == 1
    assert f"anon:{page_url('commits', 2)}" in cache.entries  # key has the next-page URL
    links = [e.link for e in cache.entries.values() if e.link]
    assert links == [link_header(page_url("commits", 2), page_url("commits", 2))]


async def test_error_responses_are_not_cached(mock_api: respx.MockRouter) -> None:
    route = mock_api.get(PREFIX).mock(side_effect=[httpx.Response(500), json_response("repo")])
    cache = DictCache()

    async with make_client(cache=cache) as client:
        with pytest.raises(GitHubError):
            await client.get_repo(OWNER, REPO)
        assert cache.entries == {}
        await client.get_repo(OWNER, REPO)

    assert route.call_count == 2
    assert list(cache.entries) == [f"anon:{API}{PREFIX}"]


# --------------------------------------------------------------------------- fetch_snapshot


async def test_fetch_snapshot_full_scenario(mock_api: respx.MockRouter) -> None:
    register_repo_routes(mock_api)

    async with make_client() as client:
        snapshot = await client.fetch_snapshot(OWNER, REPO, SINCE)

    assert snapshot.repo.full_name == "acme/rocket"
    assert snapshot.since == SINCE
    assert snapshot.fetched_at == NOW
    assert len(snapshot.commits) == 5
    assert [p.number for p in snapshot.pull_requests] == [42, 41, 40, 38, 37]
    assert [i.number for i in snapshot.issues] == [43, 39, 36, 30]
    assert len(snapshot.contributors) == 5
    assert [r.tag_name for r in snapshot.releases] == ["v1.3.0-rc.1", "v1.2.0"]


async def test_fetch_snapshot_default_since_is_rounded_to_utc_midnight(
    mock_api: respx.MockRouter,
) -> None:
    routes = register_repo_routes(mock_api)
    now = datetime(2026, 11, 30, 15, 45, 12, 999, tzinfo=UTC)

    async with make_client(clock=lambda: now) as client:
        snapshot = await client.fetch_snapshot(OWNER, REPO)

    assert snapshot.since == SINCE  # 90 days before 2026-11-30, at 00:00 UTC
    assert routes["commits_p1"].calls.last.request.url.params["since"] == "2026-09-01T00:00:00Z"


async def test_fetch_snapshot_since_days_and_non_utc_clock(mock_api: respx.MockRouter) -> None:
    register_repo_routes(mock_api)
    # 01:30 at UTC+3 is still the previous day in UTC.
    now = datetime(2026, 12, 1, 1, 30, tzinfo=timezone(timedelta(hours=3)))

    async with make_client(clock=lambda: now) as client:
        snapshot = await client.fetch_snapshot(OWNER, REPO, since_days=30)

    assert snapshot.since == datetime(2026, 10, 31, tzinfo=UTC)


async def test_fetch_snapshot_converts_aware_since_to_utc(mock_api: respx.MockRouter) -> None:
    register_repo_routes(mock_api)
    since = datetime(2026, 9, 1, 3, 0, tzinfo=timezone(timedelta(hours=3)))

    async with make_client() as client:
        snapshot = await client.fetch_snapshot(OWNER, REPO, since)

    assert snapshot.since == SINCE
    assert snapshot.since.tzinfo == UTC


async def test_fetch_snapshot_rejects_naive_since(client: GitHubClient) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        await client.fetch_snapshot(OWNER, REPO, datetime(2026, 9, 1))


async def test_fetch_snapshot_missing_repo_fails_fast(mock_api: respx.MockRouter) -> None:
    routes = register_repo_routes(mock_api)
    routes["repo"].mock(return_value=json_response("not_found", status=404))

    async with make_client() as client:
        with pytest.raises(RepoNotFound):
            await client.fetch_snapshot(OWNER, REPO, SINCE)

    assert len(mock_api.calls) == 1


# --------------------------------------------------------------------------- concurrency


async def test_max_concurrency_limits_in_flight_requests() -> None:
    in_flight = 0
    peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        for _ in range(5):
            await asyncio.sleep(0)
        in_flight -= 1
        return json_response("repo")

    transport = httpx.MockTransport(handler)
    async with make_client(transport=transport, max_concurrency=2) as client:
        repos = await asyncio.gather(*(client.get_repo(OWNER, REPO) for _ in range(6)))

    assert len(repos) == 6
    assert peak == 2


# --------------------------------------------------------------------------- parse_next_link


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, None),
        ("", None),
        ('<https://api.github.com/x?page=2>; rel="next"', "https://api.github.com/x?page=2"),
        (
            '<https://api.github.com/x?page=1>; rel="prev", '
            '<https://api.github.com/x?page=3>; rel="next", '
            '<https://api.github.com/x?page=9>; rel="last"',
            "https://api.github.com/x?page=3",
        ),
        (
            '<https://api.github.com/x?page=1>; rel="first", '
            '<https://api.github.com/x?page=4>; rel="prev"',
            None,
        ),
        ("<https://api.github.com/x?page=2>;rel=next", "https://api.github.com/x?page=2"),
        ("garbage", None),
    ],
    ids=["none", "empty", "only-next", "next-among-others", "last-page", "unquoted", "garbage"],
)
def test_parse_next_link(header: str | None, expected: str | None) -> None:
    assert parse_next_link(header) == expected


# --------------------------------------------------------------------------- cache identity


async def test_cache_key_is_prefixed_with_token_fingerprint(mock_api: respx.MockRouter) -> None:
    mock_api.get(PREFIX).mock(return_value=json_response("repo"))
    cache = DictCache()

    async with make_client(token=TOKEN, cache=cache) as client:
        await client.get_repo(OWNER, REPO)

    fingerprint = hashlib.sha256(TOKEN.encode()).hexdigest()[:12]
    assert list(cache.entries) == [f"{fingerprint}:{API}{PREFIX}"]
    assert all(TOKEN not in repr(entry) for entry in cache.entries.values())


async def test_cached_responses_are_not_shared_between_identities(
    mock_api: respx.MockRouter,
) -> None:
    route = mock_api.get(PREFIX).mock(return_value=json_response("repo"))
    cache = DictCache()

    for token in (TOKEN, None, "ghp_OtherToken", TOKEN):
        async with make_client(token=token, cache=cache) as client:
            await client.get_repo(OWNER, REPO)

    assert route.call_count == 3  # the last run reuses the first token's entry
    assert len(cache.entries) == 3
    assert f"anon:{API}{PREFIX}" in cache.entries


async def test_corrupt_cached_body_is_ignored_and_refetched(mock_api: respx.MockRouter) -> None:
    route = mock_api.get(PREFIX).mock(return_value=json_response("repo", headers={"ETag": '"v2"'}))
    key = f"anon:{API}{PREFIX}"
    cache = DictCache()
    cache.put(CachedResponse(url=key, etag='"v1"', body="{not json", link=None, fetched_at=NOW))

    async with make_client(cache=cache) as client:
        repo = await client.get_repo(OWNER, REPO)

    assert repo.full_name == "acme/rocket"
    assert route.call_count == 1
    assert "If-None-Match" not in route.calls.last.request.headers
    assert cache.entries[key].etag == '"v2"'


# --------------------------------------------------------------------------- unexpected data


async def test_non_json_200_body_raises_github_error_and_is_not_cached(
    mock_api: respx.MockRouter,
) -> None:
    mock_api.get(PREFIX).mock(return_value=httpx.Response(200, text="<html>proxy</html>"))
    cache = DictCache()

    async with make_client(token=TOKEN, cache=cache) as client:
        with pytest.raises(GitHubError) as exc_info:
            await client.get_repo(OWNER, REPO)

    message = str(exc_info.value)
    assert message.startswith(f"Unexpected response from GitHub for {PREFIX}:")
    assert "not valid JSON" in message
    assert TOKEN not in message
    assert cache.entries == {}


async def test_repo_with_missing_field_raises_github_error(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    data = load_github_fixture("repo")
    del data["full_name"]
    mock_api.get(PREFIX).mock(return_value=json_response(data))

    with pytest.raises(GitHubError) as exc_info:
        await client.get_repo(OWNER, REPO)

    assert str(exc_info.value) == (
        f"Unexpected response from GitHub for {PREFIX}: missing field 'full_name'"
    )
    assert exc_info.value.status_code is None


async def test_repo_with_invalid_field_raises_github_error(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    data = load_github_fixture("repo") | {"stargazers_count": "lots"}
    mock_api.get(PREFIX).mock(return_value=json_response(data))

    with pytest.raises(GitHubError) as exc_info:
        await client.get_repo(OWNER, REPO)

    message = str(exc_info.value)
    assert message.startswith(f"Unexpected response from GitHub for {PREFIX}: invalid field")
    assert "stargazers_count" in message
    assert "\n" not in message


@pytest.mark.parametrize("endpoint", ["commits", "pulls", "issues", "contributors", "releases"])
async def test_list_items_with_missing_fields_raise_github_error(
    mock_api: respx.MockRouter, client: GitHubClient, endpoint: str
) -> None:
    mock_api.get(f"{PREFIX}/{endpoint}").mock(return_value=json_response([{}]))
    methods: dict[str, Callable[[], Awaitable[object]]] = {
        "commits": lambda: client.list_commits(OWNER, REPO, SINCE),
        "pulls": lambda: client.list_pull_requests(OWNER, REPO, SINCE),
        "issues": lambda: client.list_issues(OWNER, REPO, SINCE),
        "contributors": lambda: client.list_contributors(OWNER, REPO),
        "releases": lambda: client.list_releases(OWNER, REPO, SINCE),
    }

    with pytest.raises(GitHubError) as exc_info:
        await methods[endpoint]()

    assert str(exc_info.value).startswith(
        f"Unexpected response from GitHub for {PREFIX}/{endpoint}: missing field"
    )


async def test_wrongly_typed_value_raises_github_error(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    mock_api.get(f"{PREFIX}/pulls").mock(return_value=json_response([{"updated_at": 12}]))

    with pytest.raises(GitHubError) as exc_info:
        await client.list_pull_requests(OWNER, REPO, SINCE)

    assert str(exc_info.value).startswith(
        f"Unexpected response from GitHub for {PREFIX}/pulls: TypeError:"
    )


async def test_list_endpoint_returning_object_raises_github_error(
    mock_api: respx.MockRouter, client: GitHubClient
) -> None:
    mock_api.get(f"{PREFIX}/commits").mock(return_value=json_response({"message": "?"}))

    with pytest.raises(GitHubError) as exc_info:
        await client.list_commits(OWNER, REPO, SINCE)

    assert str(exc_info.value) == (
        f"Unexpected response from GitHub for {PREFIX}/commits: expected a JSON list"
    )


# --------------------------------------------------------------------------- rate-limit edge cases


SECONDARY_MESSAGE = {
    "message": "You have exceeded a secondary rate limit. Please wait a few minutes before "
    "you try again."
}


async def test_403_secondary_rate_limit_message_waits_default_period(
    mock_api: respx.MockRouter,
) -> None:
    route = mock_api.get(PREFIX).mock(
        side_effect=[
            json_response(SECONDARY_MESSAGE, status=403, headers=rate_headers(4000, NOW)),
            json_response("repo"),
        ]
    )
    sleep = FakeSleep()

    async with make_client(sleep=sleep) as client:
        await client.get_repo(OWNER, REPO)

    assert route.call_count == 2
    assert sleep.calls == [client_module.DEFAULT_SECONDARY_WAIT_SECONDS]


async def test_403_secondary_rate_limit_respects_max_wait(mock_api: respx.MockRouter) -> None:
    mock_api.get(PREFIX).mock(return_value=json_response(SECONDARY_MESSAGE, status=403))
    sleep = FakeSleep()

    async with make_client(sleep=sleep, max_rate_limit_wait_seconds=30.0) as client:
        with pytest.raises(RateLimited) as exc_info:
            await client.get_repo(OWNER, REPO)

    assert sleep.calls == []
    assert exc_info.value.status_code == 403


@pytest.mark.parametrize(
    "header",
    ["X-RateLimit-Remaining", "X-RateLimit-Reset", "X-RateLimit-Limit"],
)
async def test_malformed_rate_limit_headers_are_ignored(
    mock_api: respx.MockRouter, header: str
) -> None:
    headers = rate_headers(10, NOW) | {header: "not-a-number"}
    mock_api.get(PREFIX).mock(return_value=json_response("repo", headers=headers))

    async with make_client() as client:
        repo = await client.get_repo(OWNER, REPO)
        assert client.rate_limit is None

    assert repo.full_name == "acme/rocket"


async def test_rate_limit_keeps_lowest_remaining_within_a_window(
    mock_api: respx.MockRouter,
) -> None:
    window = NOW + timedelta(minutes=30)
    next_window = window + timedelta(hours=1)
    mock_api.get(PREFIX).mock(
        side_effect=[
            json_response("repo", headers=rate_headers(100, window)),
            json_response("repo", headers=rate_headers(150, window)),  # older, out of order
            json_response("repo", headers=rate_headers(4999, next_window)),
            json_response("repo", headers=rate_headers(1, window)),  # stale window
        ]
    )
    seen: list[tuple[int, datetime]] = []

    async with make_client() as client:
        for _ in range(4):
            await client.get_repo(OWNER, REPO)
            assert client.rate_limit is not None
            seen.append((client.rate_limit.remaining, client.rate_limit.reset_at))

    assert seen == [(100, window), (100, window), (4999, next_window), (4999, next_window)]
