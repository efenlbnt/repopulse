"""HTTP tests for the FastAPI app (``httpx.AsyncClient`` + ``ASGITransport``, no network).

Most tests inject a fake ``analyze`` that records its calls and can be held back with an
``asyncio.Event``; one end-to-end test runs the real ``analyze_repository`` against the
respx-mocked GitHub fixtures. Background jobs are awaited with the ``drain_tasks`` fixture.
"""

import asyncio
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from repopulse import __version__
from repopulse.api.app import create_app
from repopulse.api.ratelimit import RateLimiter
from repopulse.config import Settings
from repopulse.github import AuthenticationError, GitHubError, RateLimited, RepoNotFound
from repopulse.models import Repo, RepoSnapshot
from repopulse.report import AnalysisReport, build_report
from repopulse.report.html import render_html
from tests.fixtures.github_api import API, mock_github
from tests.metrics_factories import commit, contributor, dt, issue, pr
from tests.test_api_ratelimit import FakeClock

type Drain = Callable[[], Awaitable[None]]

LEAK_MARKER = "ghp_secret_value_from_the_exception"
ANALYSIS_PATHS = ("/repos/{owner}/{repo}/metrics", "/repos/{owner}/{repo}/report")


def _report() -> AnalysisReport:
    since, now = dt(2026, 9, 1), dt(2026, 11, 30)
    snapshot = RepoSnapshot(
        repo=Repo(
            full_name="acme/rocket",
            description="Rockets",
            default_branch="main",
            stargazers_count=10,
            forks_count=2,
            open_issues_count=1,
            created_at=dt(2020, 1, 1),
            pushed_at=now,
            archived=False,
            language="Python",
            license_spdx_id="MIT",
        ),
        since=since,
        fetched_at=now,
        commits=(commit("alice", dt(2026, 10, 1)), commit("bob", dt(2026, 10, 8))),
        pull_requests=(pr(1, dt(2026, 10, 2), merged=dt(2026, 10, 3)),),
        issues=(issue(2, dt(2026, 10, 5)),),
        contributors=(contributor("alice", 10), contributor("bob", 4)),
    )
    return build_report(snapshot, tool_version="0.0.0", generated_at=now, cache_enabled=True)


REPORT = _report()


@dataclass(frozen=True)
class Call:
    owner: str
    repo: str
    settings: Settings
    since: datetime | None
    since_days: int | None
    no_ai: bool


class FakeAnalyze:
    """Stand-in for ``analyze_repository``.

    Clear :attr:`release` to keep jobs running; :attr:`errors` maps a repo name to the
    exception its analysis raises.
    """

    def __init__(self) -> None:
        self.calls: list[Call] = []
        self.errors: dict[str, Exception] = {}
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.cancelled = False

    async def __call__(
        self,
        owner: str,
        repo: str,
        *,
        settings: Settings,
        since: datetime | None,
        since_days: int | None,
        no_ai: bool,
    ) -> AnalysisReport:
        self.calls.append(Call(owner, repo, settings, since, since_days, no_ai))
        self.started.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        if (error := self.errors.get(repo)) is not None:
            raise error
        return REPORT


def _client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _finished_job(
    client: httpx.AsyncClient, accepted: httpx.Response, drain: Drain
) -> dict[str, Any]:
    """Wait for the job behind a 202 response and return its final state."""
    assert accepted.status_code == 202
    await drain()
    response = await client.get(accepted.headers["location"])
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert body["status"] in ("done", "failed")
    return body


def _retry_after(response: httpx.Response) -> int:
    return int(response.headers["retry-after"])


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(cache_path=tmp_path / "cache.sqlite3")


@pytest.fixture
def fake() -> FakeAnalyze:
    return FakeAnalyze()


@pytest.fixture
async def client(settings: Settings, fake: FakeAnalyze) -> AsyncIterator[httpx.AsyncClient]:
    async with _client(create_app(settings, analyze=fake)) as client:
        yield client


# --------------------------------------------------------------------------- service


async def test_health(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


async def test_openapi_schema_and_swagger_ui(client: httpx.AsyncClient) -> None:
    spec = (await client.get("/openapi.json")).json()

    assert spec["openapi"].startswith("3.")
    assert spec["info"]["version"] == __version__
    assert set(spec["paths"]) == {"/health", *ANALYSIS_PATHS, "/jobs/{job_id}"}
    assert {"AnalysisReport", "JobResponse", "ErrorResponse", "HealthResponse"} <= set(
        spec["components"]["schemas"]
    )
    for path in ANALYSIS_PATHS:
        documented = set(spec["paths"][path]["get"]["responses"])
        assert {"200", "202", "404", "422", "429", "502", "503"} <= documented

    # Only /report's 200 is HTML; its 202 and error bodies are JSON (as on /metrics).
    report_path = "/repos/{owner}/{repo}/report"
    for path in (*ANALYSIS_PATHS, "/jobs/{job_id}"):
        for status, response in spec["paths"][path]["get"]["responses"].items():
            html = (path, status) == (report_path, "200")
            assert list(response["content"]) == ["text/html" if html else "application/json"]
    report = spec["paths"][report_path]["get"]["responses"]
    assert report["202"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/JobResponse"
    }
    for status in ("404", "422", "429", "500", "502", "503"):
        assert report[status]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ErrorResponse"
        }
    for path in ANALYSIS_PATHS:
        unavailable = spec["paths"][path]["get"]["responses"]["503"]["content"]
        assert "budget" in unavailable["application/json"]["examples"]
    job_limited = spec["paths"]["/jobs/{job_id}"]["get"]["responses"]["429"]
    assert set(job_limited["content"]["application/json"]["examples"]) == {"requests"}

    docs = await client.get("/docs")
    assert docs.status_code == 200
    assert docs.headers["content-type"].startswith("text/html")


# --------------------------------------------------------------------------- jobs


async def test_result_is_computed_in_a_job_then_served(
    client: httpx.AsyncClient, fake: FakeAnalyze, drain_tasks: Drain
) -> None:
    fake.release.clear()

    accepted = await client.get("/repos/acme/rocket/metrics")
    assert accepted.status_code == 202
    job = accepted.json()
    assert accepted.headers["location"] == f"/jobs/{job['job_id']}"
    assert job == {
        "job_id": job["job_id"],
        "status": "pending",
        "result_url": None,
        "report_url": None,
        "error": None,
    }

    await fake.started.wait()
    running = (await client.get(accepted.headers["location"])).json()
    assert running["status"] == "running"
    assert running["result_url"] is None

    fake.release.set()
    done = await _finished_job(client, accepted, drain_tasks)
    assert done["status"] == "done"
    assert done["error"] is None
    assert done["result_url"] == "/repos/acme/rocket/metrics?since=90d"
    assert done["report_url"] == "/repos/acme/rocket/report?since=90d"

    metrics = await client.get(done["result_url"])
    assert metrics.status_code == 200
    assert metrics.headers["content-type"] == "application/json"
    assert AnalysisReport.model_validate_json(metrics.content) == REPORT

    report = await client.get(done["report_url"])
    assert report.status_code == 200
    assert report.headers["content-type"].startswith("text/html")
    assert report.text == render_html(REPORT)

    assert len(fake.calls) == 1


async def test_same_analysis_shares_one_job(
    client: httpx.AsyncClient, fake: FakeAnalyze, drain_tasks: Drain
) -> None:
    fake.release.clear()

    responses = [
        await client.get("/repos/acme/rocket/metrics?since=12w"),
        await client.get("/repos/acme/rocket/metrics?since=84d"),  # same window as 12w
        await client.get("/repos/ACME/Rocket/metrics?since=12w"),  # case-insensitive
        await client.get("/repos/acme/rocket/report?since=12w"),  # report shares the job
    ]
    assert [r.status_code for r in responses] == [202] * 4
    assert len({r.json()["job_id"] for r in responses}) == 1
    assert len({r.headers["location"] for r in responses}) == 1

    fake.release.set()
    await drain_tasks()
    assert (await client.get("/repos/acme/rocket/metrics?since=84d")).status_code == 200
    assert (await client.get("/repos/Acme/ROCKET/report?since=12w")).status_code == 200
    assert len(fake.calls) == 1


async def test_different_windows_get_different_jobs(
    client: httpx.AsyncClient, fake: FakeAnalyze, drain_tasks: Drain
) -> None:
    fake.release.clear()

    ids = {
        (await client.get(f"/repos/acme/rocket/metrics?since={since}")).json()["job_id"]
        for since in ("30d", "90d", "2026-01-01")
    }
    other = (await client.get("/repos/acme/other/metrics?since=30d")).json()["job_id"]

    assert len(ids | {other}) == 4
    fake.release.set()
    await drain_tasks()
    assert len(fake.calls) == 4


@pytest.mark.parametrize(
    ("query", "since", "since_days", "result_query"),
    [
        ("", None, 90, "90d"),  # settings.default_since_days
        ("?since=12w", None, 84, "84d"),
        ("?since=2026-01-01", datetime(2026, 1, 1, tzinfo=UTC), None, "2026-01-01"),
    ],
)
async def test_since_is_passed_to_analyze(
    client: httpx.AsyncClient,
    fake: FakeAnalyze,
    settings: Settings,
    drain_tasks: Drain,
    query: str,
    since: datetime | None,
    since_days: int | None,
    result_query: str,
) -> None:
    done = await _finished_job(
        client, await client.get(f"/repos/acme/rocket/report{query}"), drain_tasks
    )

    assert fake.calls == [Call("acme", "rocket", settings, since, since_days, no_ai=True)]
    assert done["result_url"] == f"/repos/acme/rocket/metrics?since={result_query}"


async def test_api_never_asks_for_an_ai_summary(
    tmp_path: Path, fake: FakeAnalyze, drain_tasks: Drain
) -> None:
    settings = Settings(
        cache_path=tmp_path / "cache.sqlite3", anthropic_api_key=SecretStr("sk-ant-test")
    )
    async with _client(create_app(settings, analyze=fake)) as client:
        await client.get("/repos/acme/rocket/metrics")
        await client.get("/repos/acme/other/report?since=2026-01-01")
        await drain_tasks()

    assert len(fake.calls) == 2
    assert all(call.no_ai is True for call in fake.calls)


async def test_unknown_job_is_404(client: httpx.AsyncClient) -> None:
    response = await client.get("/jobs/does-not-exist")

    assert response.status_code == 404
    assert isinstance(response.json()["detail"], str)


async def test_shutdown_cancels_running_jobs(settings: Settings, fake: FakeAnalyze) -> None:
    # ASGITransport does not run the lifespan, so enter it by hand.
    app = create_app(settings, analyze=fake)
    fake.release.clear()
    async with app.router.lifespan_context(app), _client(app) as client:
        assert (await client.get("/repos/acme/rocket/metrics")).status_code == 202
        await fake.started.wait()

    assert fake.cancelled
    assert asyncio.all_tasks() == {asyncio.current_task()}


# --------------------------------------------------------------------------- errors


@pytest.mark.parametrize(
    "path",
    [
        "/repos/-acme/rocket/metrics",
        "/repos/" + "a" * 40 + "/rocket/report",
        "/repos/acme/rocket/metrics?since=abc",
        "/repos/acme/rocket/report?since=0d",
        "/repos/acme/rocket/metrics?since=2999-01-01",
        "/repos/acme/rocket/metrics?since=2026-02-30",
    ],
)
async def test_invalid_input_is_422(
    client: httpx.AsyncClient, fake: FakeAnalyze, path: str
) -> None:
    response = await client.get(path)

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str)
    assert fake.calls == []


@pytest.mark.parametrize(
    ("make_error", "status", "has_retry_after"),
    [
        (lambda: RepoNotFound("acme", "rocket"), 404, False),
        (lambda: RateLimited(datetime.now(UTC) + timedelta(seconds=120)), 503, True),
        (AuthenticationError, 503, False),
        (lambda: GitHubError(f"500 from GitHub, token {LEAK_MARKER}", status_code=500), 502, False),
        (lambda: RuntimeError(f"unexpected, token {LEAK_MARKER}"), 500, False),
    ],
    ids=["not-found", "rate-limited", "auth", "github-error", "unexpected"],
)
async def test_analysis_errors_map_to_http_statuses(
    client: httpx.AsyncClient,
    fake: FakeAnalyze,
    drain_tasks: Drain,
    make_error: Callable[[], Exception],
    status: int,
    has_retry_after: bool,
) -> None:
    error = make_error()
    fake.errors["rocket"] = error

    job = await _finished_job(client, await client.get("/repos/acme/rocket/metrics"), drain_tasks)
    response = await client.get("/repos/acme/rocket/metrics")

    assert job["status"] == "failed"
    assert (job["result_url"], job["report_url"]) == (None, None)
    assert response.status_code == status
    assert response.json() == {"detail": job["error"]}
    for text in (response.text, str(job)):
        assert str(error) not in text  # fixed messages only: no exception text
        assert LEAK_MARKER not in text
    if has_retry_after:
        assert 1 <= _retry_after(response) <= 120
    else:
        assert "retry-after" not in response.headers


async def test_rate_limit_reset_in_the_past_still_sends_retry_after(
    client: httpx.AsyncClient, fake: FakeAnalyze, drain_tasks: Drain
) -> None:
    fake.errors["rocket"] = RateLimited(datetime.now(UTC) - timedelta(minutes=5))
    await _finished_job(client, await client.get("/repos/acme/rocket/metrics"), drain_tasks)

    response = await client.get("/repos/acme/rocket/metrics")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "1"


async def test_failed_job_error_is_reported_once_then_retried(
    client: httpx.AsyncClient, fake: FakeAnalyze, drain_tasks: Drain
) -> None:
    fake.errors["rocket"] = RepoNotFound("acme", "rocket")
    failed = await client.get("/repos/acme/rocket/metrics")
    await drain_tasks()

    # metrics and report share the job, so the error is reported once across both.
    first = await client.get("/repos/acme/rocket/report")
    assert first.status_code == 404
    assert "acme/rocket" in first.json()["detail"]

    del fake.errors["rocket"]
    retry = await client.get("/repos/acme/rocket/metrics")
    assert retry.status_code == 202
    assert retry.json()["job_id"] != failed.json()["job_id"]
    await drain_tasks()
    assert (await client.get("/repos/acme/rocket/metrics")).status_code == 200
    assert len(fake.calls) == 2

    # The failed job stays readable by id until it expires.
    old = (await client.get(failed.headers["location"])).json()
    assert old["status"] == "failed"
    assert old["error"] == first.json()["detail"]


# --------------------------------------------------------------------------- rate limits


async def test_request_limit_returns_429_with_retry_after(
    tmp_path: Path, fake: FakeAnalyze
) -> None:
    settings = Settings(cache_path=tmp_path / "cache.sqlite3", api_requests_per_minute=2)
    async with _client(create_app(settings, analyze=fake)) as client:
        assert (await client.get("/jobs/x")).status_code == 404
        assert (await client.get("/jobs/x")).status_code == 404

        for path in ("/jobs/x", "/repos/acme/rocket/metrics", "/repos/acme/rocket/report"):
            limited = await client.get(path)
            assert limited.status_code == 429
            assert isinstance(limited.json()["detail"], str)
            assert 1 <= _retry_after(limited) <= 60

        for _ in range(5):  # /health is never limited
            assert (await client.get("/health")).status_code == 200
    assert fake.calls == []


async def test_new_analysis_limit_does_not_count_existing_results(
    tmp_path: Path, fake: FakeAnalyze, drain_tasks: Drain
) -> None:
    settings = Settings(cache_path=tmp_path / "cache.sqlite3", api_analyses_per_hour=1)
    async with _client(create_app(settings, analyze=fake)) as client:
        fake.release.clear()
        accepted = await client.get("/repos/acme/rocket/metrics")
        assert (await client.get("/repos/acme/rocket/report")).status_code == 202  # running
        fake.release.set()
        await drain_tasks()
        assert (await client.get("/repos/acme/rocket/metrics")).status_code == 200  # cached

        limited = await client.get("/repos/acme/other/metrics")
        assert limited.status_code == 429
        assert isinstance(limited.json()["detail"], str)
        assert 1 <= _retry_after(limited) <= 3600

        # Job lookups are not new analyses.
        assert (await client.get(accepted.headers["location"])).status_code == 200
    assert [call.repo for call in fake.calls] == ["rocket"]


async def test_rate_limiters_are_only_used_on_the_event_loop_thread(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, drain_tasks: Drain
) -> None:
    # RateLimiter is not thread-safe: a sync dependency would run it in FastAPI's
    # threadpool, where concurrent requests could exceed the limit or break its sweep.
    threads: set[int] = set()

    def spy(method: Callable[..., float | None]) -> Callable[..., float | None]:
        def wrapper(self: RateLimiter, key: str) -> float | None:
            threads.add(threading.get_ident())
            return method(self, key)

        return wrapper

    monkeypatch.setattr(RateLimiter, "hit", spy(RateLimiter.hit))
    monkeypatch.setattr(RateLimiter, "check", spy(RateLimiter.check))

    await client.get("/jobs/x")
    await client.get("/repos/acme/rocket/metrics")  # request + analysis limits
    await client.get("/repos/acme/other/report")
    await drain_tasks()

    assert threads == {threading.get_ident()}


async def test_global_analysis_limit_spans_client_ips(
    tmp_path: Path, fake: FakeAnalyze, drain_tasks: Drain
) -> None:
    settings = Settings(
        cache_path=tmp_path / "cache.sqlite3", api_global_analyses_per_hour=2, api_trust_proxy=True
    )
    fake.release.clear()

    async with _client(create_app(settings, analyze=fake)) as client:

        async def get(path: str, ip: str) -> httpx.Response:
            return await client.get(path, headers={"X-Forwarded-For": ip})

        assert (await get("/repos/acme/rocket/metrics", "203.0.113.1")).status_code == 202
        assert (await get("/repos/acme/other/metrics", "203.0.113.2")).status_code == 202
        # A running job is reused, not a new analysis.
        assert (await get("/repos/acme/rocket/report", "203.0.113.3")).status_code == 202

        limited = await get("/repos/acme/third/metrics", "203.0.113.3")
        assert limited.status_code == 503
        assert limited.json() == {
            "detail": "The server's analysis budget is used up; try again later."
        }
        assert 1 <= _retry_after(limited) <= 3600

        fake.release.set()
        await drain_tasks()
        # Finished results are served even when the budget is used up.
        assert (await get("/repos/acme/rocket/metrics", "203.0.113.3")).status_code == 200
    assert [call.repo for call in fake.calls] == ["rocket", "other"]


async def test_a_request_refused_by_one_analysis_limit_uses_none_of_the_other(
    tmp_path: Path, fake: FakeAnalyze, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeClock()
    monkeypatch.setattr("repopulse.api.app.RateLimiter", partial(RateLimiter, clock=clock))
    settings = Settings(
        cache_path=tmp_path / "cache.sqlite3",
        api_analyses_per_hour=1,
        api_global_analyses_per_hour=2,
        api_trust_proxy=True,
    )

    async with _client(create_app(settings, analyze=fake)) as client:

        async def status(repo: str, ip: str) -> int:
            response = await client.get(
                f"/repos/acme/{repo}/metrics", headers={"X-Forwarded-For": ip}
            )
            return response.status_code

        assert await status("one", "203.0.113.1") == 202
        assert await status("two", "203.0.113.1") == 429  # per-IP limit: global untouched
        assert await status("two", "203.0.113.2") == 202  # so the global budget had room

        clock.now += 1800
        assert await status("three", "203.0.113.3") == 503  # global limit: IP untouched
        clock.now += 1800  # the first two analyses leave the global window
        assert await status("three", "203.0.113.3") == 202  # so this IP still had room


async def test_trusted_proxy_limits_by_the_rightmost_forwarded_for(
    tmp_path: Path, fake: FakeAnalyze
) -> None:
    settings = Settings(
        cache_path=tmp_path / "cache.sqlite3", api_requests_per_minute=1, api_trust_proxy=True
    )

    async with _client(create_app(settings, analyze=fake)) as client:
        statuses = [
            (await client.get("/jobs/x", headers={"X-Forwarded-For": value})).status_code
            for value in (
                "6.6.6.6, 203.0.113.7",
                "7.7.7.7, 203.0.113.7",  # spoofed left-hand entries: same client
                "203.0.113.8",
            )
        ]

    assert statuses == [404, 429, 404]


async def test_forwarded_for_is_ignored_without_a_trusted_proxy(
    tmp_path: Path, fake: FakeAnalyze
) -> None:
    settings = Settings(cache_path=tmp_path / "cache.sqlite3", api_requests_per_minute=1)
    async with _client(create_app(settings, analyze=fake)) as client:
        first = await client.get("/jobs/x", headers={"X-Forwarded-For": "203.0.113.7"})
        second = await client.get("/jobs/x", headers={"X-Forwarded-For": "203.0.113.8"})

    assert (first.status_code, second.status_code) == (404, 429)


# --------------------------------------------------------------------------- end to end


async def test_end_to_end_with_real_analysis_and_no_ai(tmp_path: Path, drain_tasks: Drain) -> None:
    """Real ``analyze_repository`` against mocked GitHub; an API key must not trigger AI."""
    settings = Settings(
        cache_path=tmp_path / "cache.sqlite3",
        github_token=SecretStr("ghp_test"),
        anthropic_api_key=SecretStr("sk-ant-test"),
    )
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as router:
        github = mock_github(router)
        anthropic = router.route(host="api.anthropic.com").respond(500)

        async with _client(create_app(settings)) as client:
            accepted = await client.get("/repos/acme/rocket/metrics?since=2026-09-01")
            job = await _finished_job(client, accepted, drain_tasks)
            assert job["status"] == "done", job
            metrics = await client.get(job["result_url"])
            report = await client.get(job["report_url"])

    assert metrics.status_code == 200
    body = metrics.json()
    assert body["repo"]["full_name"] == "acme/rocket"
    assert body["window"]["since"].startswith("2026-09-01")
    assert body["ai_summary"] is None
    assert not anthropic.called
    assert github[""].call_count == 1
    assert github[""].calls.last.request.url == httpx.URL(API)
    assert report.status_code == 200
    assert report.headers["content-type"].startswith("text/html")
    assert report.text == render_html(AnalysisReport.model_validate(body))
