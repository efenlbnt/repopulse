"""FastAPI application serving the RepoPulse analysis over HTTP.

Run with ``uvicorn repopulse.api.app:app``. Analyses run as in-memory background jobs:
a request for a result that is not ready yet gets ``202 Accepted`` and a job to poll.
"""

import math
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any, Protocol

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from repopulse import __version__
from repopulse.api.jobs import Job, JobError, JobStore, Since
from repopulse.api.models import ErrorResponse, HealthResponse, JobResponse, JobStatus
from repopulse.api.ratelimit import RateLimiter
from repopulse.config import Settings, get_settings
from repopulse.report import AnalysisReport
from repopulse.report.html import render_html
from repopulse.service import analyze_repository
from repopulse.validation import is_valid_repo, parse_since


class Analyze(Protocol):
    """Signature the API needs from :func:`repopulse.service.analyze_repository`."""

    def __call__(
        self,
        owner: str,
        repo: str,
        *,
        settings: Settings,
        since: datetime | None,
        since_days: int | None,
        no_ai: bool,
    ) -> Awaitable[AnalysisReport]: ...  # pragma: no cover


_DESCRIPTION = """\
Commit, pull request, issue and contributor metrics plus a 0-100 health score for any
public GitHub repository.

**Flow.** Analyses run in the background. The first request for a repository and window
returns `202 Accepted` with a job and a `Location: /jobs/{job_id}` header. Poll
`GET /jobs/{job_id}` until `status` is `done`, then follow `result_url` (JSON) or
`report_url` (HTML); both now return `200`. Finished results are kept in memory (one hour
by default, `REPOPULSE_API_RESULT_TTL_SECONDS`).

**No AI summary.** The API never generates AI summaries: `ai_summary` is always `null`.
The AI summary is available in the CLI only, with your own `ANTHROPIC_API_KEY`.

**Limits.** Requests are rate-limited per client IP (`429` with `Retry-After`). New
analyses also share a server-wide hourly budget (`503` with `Retry-After`).
"""

_RETRY_AFTER_HEADER: dict[str, Any] = {
    "Retry-After": {"description": "Seconds to wait before retrying", "schema": {"type": "integer"}}
}


def _error(description: str, **examples: str) -> dict[str, Any]:
    """OpenAPI entry for an :class:`ErrorResponse` with named example messages."""
    return {
        "model": ErrorResponse,
        "description": description,
        "content": {
            "application/json": {
                "examples": {
                    name: {"summary": detail, "value": {"detail": detail}}
                    for name, detail in examples.items()
                }
            }
        },
    }


_JOB_ACCEPTED: dict[int | str, dict[str, Any]] = {
    202: {
        "model": JobResponse,
        "description": "Analysis started or still running; poll the job in `Location`",
        "headers": {"Location": {"description": "Job status URL", "schema": {"type": "string"}}},
        "content": {
            "application/json": {
                "example": {
                    "job_id": "3f2b9c4e8d1a4b6f9e0c7a5d2b8e1f40",
                    "status": "pending",
                    "result_url": None,
                    "report_url": None,
                    "error": None,
                }
            }
        },
    },
}
_TOO_MANY_REQUESTS = "Too many requests from this client; try again later."
_BUDGET_USED_UP = "The server's analysis budget is used up; try again later."


def _limited(**examples: str) -> dict[str, Any]:
    """OpenAPI entry for the ``429`` per-client rate limit response."""
    return {
        **_error("Too many requests from this client", **examples),
        "headers": _RETRY_AFTER_HEADER,
    }


def _schema_refs(responses: dict[int | str, dict[str, Any]]) -> dict[int | str, dict[str, Any]]:
    """``responses`` with each ``model`` replaced by a ``$ref`` under ``application/json``.

    For routes with ``response_class=HTMLResponse``: FastAPI documents a ``model`` under the
    route's media type, so the JSON bodies would also be listed as ``text/html``.
    """
    converted: dict[int | str, dict[str, Any]] = {}
    for status, entry in responses.items():
        rest = {key: value for key, value in entry.items() if key != "model"}
        ref = {"$ref": f"#/components/schemas/{entry['model'].__name__}"}
        json_content = {**rest["content"]["application/json"], "schema": ref}
        converted[status] = {**rest, "content": {"application/json": json_content}}
    return converted


_ANALYSIS_ERRORS: dict[int | str, dict[str, Any]] = {
    **_JOB_ACCEPTED,
    404: _error(
        "Repository not found",
        not_found="Repository 'fastapi/does-not-exist' was not found.",
    ),
    422: _error(
        "Invalid owner/repo or since",
        since="since: expected e.g. '90d', '12w' or 'YYYY-MM-DD', got 'yesterday'",
        repo="expected 'owner/repo', got '-bad/repo'",
    ),
    429: _limited(
        requests=_TOO_MANY_REQUESTS,
        analyses="Too many new analyses from this client; try again later.",
    ),
    500: _error(
        "Unexpected error during the analysis",
        internal="Internal error while analyzing the repository.",
    ),
    502: _error(
        "GitHub API request failed",
        github="GitHub API request failed; try again later.",
    ),
    503: {
        **_error(
            "Server-wide hourly budget for new analyses used up (`Retry-After`), GitHub rate "
            "limit (`Retry-After` when the reset time is known) or credentials problem",
            budget=_BUDGET_USED_UP,
            rate_limit="GitHub API rate limit exceeded; try again later.",
            credentials="The server cannot access the GitHub API; try again later.",
        ),
        "headers": _RETRY_AFTER_HEADER,
    },
}

_Owner = Annotated[
    str, Path(description="Repository owner (user or organization).", examples=["fastapi"])
]
_Repo = Annotated[str, Path(description="Repository name.", examples=["fastapi"])]
_Since = Annotated[
    str | None,
    Query(
        description=(
            "Analysis window: days (`90d`), weeks (`12w`) or a start date (`YYYY-MM-DD`, UTC "
            "midnight, before today). Defaults to `REPOPULSE_DEFAULT_SINCE_DAYS` (90 days)."
        ),
        openapi_examples={
            "days": {"summary": "Last 90 days", "value": "90d"},
            "weeks": {"summary": "Last 12 weeks", "value": "12w"},
            "date": {"summary": "Since a date", "value": "2026-09-01"},
        },
    ),
]


def _retry_after(seconds: float) -> dict[str, str]:
    return {"Retry-After": str(max(1, math.ceil(seconds)))}


def _too_many(seconds: float, what: str) -> HTTPException:
    return HTTPException(
        429, f"Too many {what} from this client; try again later.", headers=_retry_after(seconds)
    )


def _job_error(error: JobError) -> HTTPException:
    headers = None
    if error.retry_at is not None:
        headers = _retry_after((error.retry_at - datetime.now(UTC)).total_seconds())
    return HTTPException(error.status_code, error.detail, headers=headers)


def _format_since(since: Since) -> str:
    return f"{since}d" if isinstance(since, int) else since.date().isoformat()


def _job_response(job: Job) -> JobResponse:
    result_url = report_url = None
    if job.status is JobStatus.DONE:
        base = f"/repos/{job.owner}/{job.repo}"
        query = f"?since={_format_since(job.since)}"
        result_url, report_url = f"{base}/metrics{query}", f"{base}/report{query}"
    return JobResponse(
        job_id=job.id,
        status=job.status,
        result_url=result_url,
        report_url=report_url,
        error=job.error.detail if job.error is not None else None,
    )


def create_app(settings: Settings | None = None, analyze: Analyze | None = None) -> FastAPI:
    """Build the API.

    ``settings`` defaults to :func:`repopulse.config.get_settings`; ``analyze`` defaults
    to :func:`repopulse.service.analyze_repository` (tests inject a fake).
    """
    config = settings if settings is not None else get_settings()
    run_analysis: Analyze = analyze if analyze is not None else analyze_repository
    jobs = JobStore(
        ttl_seconds=config.api_result_ttl_seconds,
        max_concurrent=config.api_max_concurrent_analyses,
    )
    request_limit = RateLimiter(config.api_requests_per_minute, 60)
    analysis_limit = RateLimiter(config.api_analyses_per_hour, 3600)
    global_analysis_limit = RateLimiter(config.api_global_analyses_per_hour, 3600)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await jobs.aclose()

    app = FastAPI(
        title="RepoPulse",
        version=__version__,
        summary="Measure the pulse of any GitHub repository.",
        description=_DESCRIPTION,
        lifespan=lifespan,
    )

    def client_ip(request: Request) -> str:
        if config.api_trust_proxy and (forwarded := request.headers.get("x-forwarded-for")):
            # The last entry is the one appended by our (trusted) proxy.
            return forwarded.split(",")[-1].strip()
        return request.client.host if request.client is not None else "unknown"

    # async on purpose: FastAPI runs sync dependencies in a threadpool, but RateLimiter is
    # not thread-safe. Without an await, the check-and-record runs atomically on the loop.
    async def limit_requests(request: Request) -> None:
        retry = request_limit.hit(client_ip(request))
        if retry is not None:
            raise _too_many(retry, "requests")

    def resolve(request: Request, owner: str, repo: str, since: str | None) -> Job:
        """Validate the input and return the finished job, or a pending/running one."""
        full_name = f"{owner}/{repo}"
        if not is_valid_repo(full_name):
            raise HTTPException(422, f"expected 'owner/repo', got {full_name!r}")
        window: Since = config.default_since_days
        if since is not None:
            try:
                window = parse_since(since, today=datetime.now(UTC).date())
            except ValueError as exc:
                raise HTTPException(422, f"since: {exc}") from None
        job = jobs.find(owner, repo, window)
        if job is not None and job.error is not None:
            # Report a failed job's error once; the next request retries the analysis.
            jobs.forget(job)
            raise _job_error(job.error)
        if job is None:
            # Per-client limit first, so a client over its own limit gets 429 and never uses
            # the shared budget. A hit is recorded only once both limits allow the analysis.
            ip = client_ip(request)
            retry = analysis_limit.check(ip)
            if retry is not None:
                raise _too_many(retry, "new analyses")
            retry = global_analysis_limit.hit("global")
            if retry is not None:
                raise HTTPException(503, _BUDGET_USED_UP, headers=_retry_after(retry))
            analysis_limit.hit(ip)  # allowed: checked above, no await in between
            days = window if isinstance(window, int) else None
            start = window if isinstance(window, datetime) else None
            # AI summaries are deliberately never produced by the API, even when
            # ANTHROPIC_API_KEY is set on the server: the live demo is public, so every
            # anonymous visitor would add to the Anthropic bill. ai_summary is always null.
            job = jobs.start(
                owner,
                repo,
                window,
                lambda: run_analysis(
                    owner, repo, settings=config, since=start, since_days=days, no_ai=True
                ),
            )
        return job

    def accepted(job: Job) -> JSONResponse:
        return JSONResponse(
            _job_response(job).model_dump(mode="json"),
            status_code=202,
            headers={"Location": f"/jobs/{job.id}"},
        )

    @app.get(
        "/health",
        summary="Liveness check",
        description="Returns `ok` and the server's RepoPulse version. Not rate-limited.",
        response_model=HealthResponse,
    )
    async def health() -> HealthResponse:
        return HealthResponse(version=__version__)

    @app.get(
        "/repos/{owner}/{repo}/metrics",
        summary="Repository metrics (JSON)",
        description=(
            "Returns the analysis as JSON (`200`) if a result for this repository and window "
            "is ready, otherwise starts or reuses a background job and returns `202`.\n\n"
            "The `200` body is an `AnalysisReport`, the same document as the CLI's "
            "`--format json` ([JSON Schema](https://github.com/efenlbnt/repopulse/blob/main/"
            "docs/schema/analysis-report.schema.json)). `ai_summary` is always `null`.\n\n"
            "If the job failed, its error is returned once (`404`, `500`, `502` or `503`); "
            "the next request starts a new analysis."
        ),
        response_model=AnalysisReport,
        responses={
            200: {"description": "Analysis result (`AnalysisReport`, `schema_version` 1)"},
            **_ANALYSIS_ERRORS,
        },
        dependencies=[Depends(limit_requests)],
    )
    async def metrics(
        request: Request, owner: _Owner, repo: _Repo, since: _Since = None
    ) -> Response:
        job = resolve(request, owner, repo, since)
        if job.report is None:
            return accepted(job)
        # Serialized like the CLI's --format json (the public JSON schema).
        return Response(job.report.model_dump_json(), media_type="application/json")

    @app.get(
        "/repos/{owner}/{repo}/report",
        summary="Interactive HTML report",
        description=(
            "Same flow as `/metrics`, but the `200` body is the single-file HTML report "
            "(Plotly charts, works offline; about 1.2 MB). The `202` and error bodies are "
            "JSON."
        ),
        response_class=HTMLResponse,
        responses={
            200: {
                "description": "Self-contained HTML report",
                "content": {"text/html": {"example": '<!DOCTYPE html>\n<html lang="en">...'}},
            },
            **_schema_refs(_ANALYSIS_ERRORS),
        },
        dependencies=[Depends(limit_requests)],
    )
    async def report(
        request: Request, owner: _Owner, repo: _Repo, since: _Since = None
    ) -> Response:
        job = resolve(request, owner, repo, since)
        if job.report is None:
            return accepted(job)
        return HTMLResponse(render_html(job.report))

    @app.get(
        "/jobs/{job_id}",
        summary="Background job status",
        description=(
            "Poll until `status` is `done` (then `result_url` and `report_url` are set) or "
            "`failed` (then `error` is set). Jobs are dropped once the result TTL "
            "(`REPOPULSE_API_RESULT_TTL_SECONDS`, one hour by default) has passed after "
            "they finish."
        ),
        response_model=JobResponse,
        responses={
            404: _error("Unknown or expired job", not_found="Job not found."),
            429: _limited(requests=_TOO_MANY_REQUESTS),
        },
        dependencies=[Depends(limit_requests)],
    )
    async def job_status(
        job_id: Annotated[
            str,
            Path(
                description="Job id from a `202` response.",
                examples=["3f2b9c4e8d1a4b6f9e0c7a5d2b8e1f40"],
            ),
        ],
    ) -> JobResponse:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found.")
        return _job_response(job)

    return app


app = create_app()
