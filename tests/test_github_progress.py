"""Progress events emitted by :meth:`GitHubClient.fetch_snapshot` (all HTTP mocked by respx).

Scenario: the ``acme/rocket`` fixtures (see ``tests/fixtures/github/README.md``) with commits
and pull requests split over two pages, so per-page events and the PR early stop are covered.
"""

import logging
from collections.abc import Iterator

import httpx
import pytest
import respx

from repopulse.github import GitHubClient, GitHubError, RepoNotFound
from repopulse.github.client import MAX_CONTRIBUTORS
from repopulse.progress import STAGES, ProgressEvent, Stage
from tests.fixtures import link_header, load_github_fixture
from tests.fixtures.github_api import API, RATE_HEADERS, fixed_clock, mock_github

OWNER, REPO = "acme", "rocket"


def page_url(path: str, page: int) -> str:
    return f"{API}/{path}?per_page=100&page={page}"


def fixture_response(name: str, next_page: str | None = None) -> httpx.Response:
    headers = dict(RATE_HEADERS)
    if next_page is not None:
        headers["Link"] = link_header(next_page)
    return httpx.Response(200, json=load_github_fixture(name), headers=headers)


@pytest.fixture
def router() -> Iterator[respx.MockRouter]:
    """Fixture scenario with commits and pulls paginated (page 2 routes registered first)."""
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{API}/commits", params={"page": "2"}).mock(
            return_value=fixture_response("commits_page2")
        )
        mock.get(f"{API}/pulls", params={"page": "2"}).mock(
            return_value=fixture_response("pulls_page2")
        )
        routes = mock_github(mock)
        routes["/commits"].mock(
            return_value=fixture_response("commits_page1", page_url("commits", 2))
        )
        routes["/pulls"].mock(return_value=fixture_response("pulls_page1", page_url("pulls", 2)))
        yield mock


class Recorder:
    def __init__(self) -> None:
        self.events: list[ProgressEvent] = []

    def __call__(self, event: ProgressEvent) -> None:
        self.events.append(event)

    def stage(self, stage: Stage) -> list[tuple[int, bool, int | None]]:
        return [(e.count, e.done, e.total) for e in self.events if e.stage == stage]


def done_order(events: list[ProgressEvent]) -> list[Stage]:
    return [e.stage for e in events if e.done]


async def snapshot_events(sample_size: int = 100) -> Recorder:
    recorder = Recorder()
    async with GitHubClient(clock=fixed_clock) as client:
        await client.fetch_snapshot(
            OWNER, REPO, response_sample_size=sample_size, on_progress=recorder
        )
    return recorder


@pytest.mark.usefixtures("router")
async def test_every_stage_finishes_exactly_once() -> None:
    recorder = await snapshot_events()

    finished = done_order(recorder.events)
    assert sorted(finished, key=STAGES.index) == list(STAGES)
    assert len(finished) == len(set(finished))
    # repo first; list stages (concurrent) before the sampling stages.
    assert finished[0] == "repo"
    assert set(finished[1:6]) == {"commits", "pull_requests", "issues", "contributors", "releases"}
    assert set(finished[6:]) == {"reviews", "comments"}
    for stage in STAGES:  # the done event is the last event of its stage
        assert recorder.stage(stage)[-1][1] is True


@pytest.mark.usefixtures("router")
async def test_counts_match_fixture_scenario() -> None:
    recorder = await snapshot_events()

    assert recorder.stage("repo") == [(1, True, 1)]
    assert recorder.stage("commits") == [(3, False, None), (5, False, None), (5, True, None)]
    # Page 2 hits #35 (updated before ``since``): early stop, no page 3 request.
    assert recorder.stage("pull_requests") == [(3, False, None), (5, False, None), (5, True, None)]
    assert recorder.stage("issues") == [(4, False, None), (4, True, None)]
    assert recorder.stage("contributors") == [(5, False, None), (5, True, None)]
    assert recorder.stage("releases") == [(2, False, None), (2, True, None)]
    # Sample: PRs #42, #41; issues #43, #39 and #36 (no comments, so no request).
    assert recorder.stage("reviews") == [(1, False, 2), (2, False, 2), (2, True, 2)]
    assert recorder.stage("comments") == [(1, False, 3), (2, False, 3), (3, False, 3), (3, True, 3)]


@pytest.mark.usefixtures("router")
async def test_disabled_sampling_emits_single_done_event() -> None:
    recorder = await snapshot_events(sample_size=0)

    assert recorder.stage("reviews") == [(0, True, 0)]
    assert recorder.stage("comments") == [(0, True, 0)]


async def test_failing_callback_does_not_break_analysis(
    router: respx.MockRouter, caplog: pytest.LogCaptureFixture
) -> None:
    calls = 0

    def explode(event: ProgressEvent) -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("progress bar crashed")

    with caplog.at_level(logging.DEBUG, logger="repopulse.github.client"):
        async with GitHubClient(clock=fixed_clock) as client:
            snapshot = await client.fetch_snapshot(OWNER, REPO, on_progress=explode)

    assert len(snapshot.commits) == 5
    assert len(snapshot.pr_responses) == 2
    assert calls > len(STAGES)
    assert "Progress callback failed" in caplog.text


async def test_missing_repo_emits_no_events(router: respx.MockRouter) -> None:
    router.get(API).mock(return_value=httpx.Response(404, json={"message": "Not Found"}))
    recorder = Recorder()

    async with GitHubClient(clock=fixed_clock) as client:
        with pytest.raises(RepoNotFound):
            await client.fetch_snapshot(OWNER, REPO, on_progress=recorder)

    assert recorder.events == []


async def test_list_methods_without_callback_still_work(router: respx.MockRouter) -> None:
    async with GitHubClient(clock=fixed_clock) as client:
        contributors = await client.list_contributors(OWNER, REPO)

    assert len(contributors) == 5


async def test_empty_repo_commits_finish_with_zero() -> None:
    recorder = Recorder()
    with respx.mock:
        respx.get(f"{API}/commits").mock(
            return_value=httpx.Response(409, json=load_github_fixture("empty_repo_409"))
        )
        async with GitHubClient(clock=fixed_clock) as client:
            assert await client.list_commits(OWNER, REPO, fixed_clock(), on_progress=recorder) == []

    assert recorder.stage("commits") == [(0, True, None)]


async def test_contributors_too_large_finish_with_zero() -> None:
    recorder = Recorder()
    message = {"message": "The history or contributor list is too large to list contributors"}
    with respx.mock:
        respx.get(f"{API}/contributors").mock(return_value=httpx.Response(403, json=message))
        async with GitHubClient(clock=fixed_clock) as client:
            assert await client.list_contributors(OWNER, REPO, on_progress=recorder) == []

    assert recorder.stage("contributors") == [(0, True, None)]


async def test_contributors_cap_reports_capped_count() -> None:
    person = load_github_fixture("contributors")[0]
    page = [person | {"id": n, "login": f"user{n}"} for n in range(MAX_CONTRIBUTORS + 1)]
    recorder = Recorder()
    with respx.mock:
        respx.get(f"{API}/contributors").mock(
            return_value=httpx.Response(
                200, json=page, headers={"Link": link_header(page_url("contributors", 2))}
            )
        )
        async with GitHubClient(clock=fixed_clock) as client:
            result = await client.list_contributors(OWNER, REPO, on_progress=recorder)

    assert len(result) == MAX_CONTRIBUTORS
    assert recorder.stage("contributors") == [
        (MAX_CONTRIBUTORS, False, None),
        (MAX_CONTRIBUTORS, True, None),
    ]


async def test_failed_list_emits_no_done_event() -> None:
    recorder = Recorder()
    with respx.mock:
        respx.get(f"{API}/releases").mock(return_value=httpx.Response(500, json={}))
        async with GitHubClient(clock=fixed_clock) as client:
            with pytest.raises(GitHubError):
                await client.list_releases(OWNER, REPO, fixed_clock(), on_progress=recorder)

    assert recorder.events == []
