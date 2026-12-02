"""Response models of the HTTP API (besides :class:`repopulse.report.AnalysisReport`)."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class JobStatus(StrEnum):
    """Lifecycle of a background analysis job."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class JobResponse(BaseModel):
    """State of a background analysis job.

    ``result_url`` (JSON) and ``report_url`` (HTML) are set once the job is ``done``;
    ``error`` is a short, safe message once it has ``failed``.
    """

    job_id: str = Field(
        description="Job id; poll `GET /jobs/{job_id}`.",
        examples=["3f2b9c4e8d1a4b6f9e0c7a5d2b8e1f40"],
    )
    status: JobStatus = Field(
        description=(
            "`pending` (waiting for a free analysis slot), `running`, `done` or `failed`."
        ),
        examples=["done"],
    )
    result_url: str | None = Field(
        default=None,
        description="Path of the JSON result (`/metrics`); set once the job is `done`.",
        examples=["/repos/fastapi/fastapi/metrics?since=90d"],
    )
    report_url: str | None = Field(
        default=None,
        description="Path of the HTML report (`/report`); set once the job is `done`.",
        examples=["/repos/fastapi/fastapi/report?since=90d"],
    )
    error: str | None = Field(
        default=None,
        description="Short error message; set once the job has `failed`.",
        examples=[None],
    )


class HealthResponse(BaseModel):
    """Liveness check result."""

    status: Literal["ok"] = Field(default="ok", description="Always `ok`.", examples=["ok"])
    version: str = Field(description="Installed RepoPulse version.", examples=["0.1.0"])


class ErrorResponse(BaseModel):
    """Error body (FastAPI's ``{"detail": ...}`` shape)."""

    detail: str = Field(
        description="Human-readable error message.",
        examples=["Repository 'fastapi/does-not-exist' was not found."],
    )
