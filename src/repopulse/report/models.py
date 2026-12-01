"""The analysis report: the single document every output format renders.

:class:`AnalysisReport` bundles the repository, the analysis window, raw data counts,
all metrics, the health score and run metadata. The terminal view, ``--format json``
(the model serialised as-is) and later the HTML report and the API all render this one
model, so they can never disagree. :func:`build_report` is pure: it performs no I/O and
reads no clock.

The JSON form is a public contract: ``schema_version`` is bumped on any breaking change
and the JSON Schema lives in ``docs/schema/analysis-report.schema.json``.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from repopulse.ai.models import AISummary
from repopulse.metrics import HealthScore, HealthWeights, RepoMetrics, compute_metrics, health_score
from repopulse.models import Repo, RepoSnapshot, UtcDatetime

SCHEMA_VERSION: Literal[1] = 1


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AnalysisWindow(_Frozen):
    """The closed analysis window ``[since, until]``."""

    since: UtcDatetime
    until: UtcDatetime
    days: float = Field(ge=0)


class DataCounts(_Frozen):
    """How much raw data the analysis is based on."""

    commits: int = Field(ge=0)
    pull_requests: int = Field(ge=0)
    merged_pull_requests: int = Field(ge=0)
    issues: int = Field(ge=0)
    contributors: int = Field(ge=0)
    releases: int = Field(ge=0)
    response_sample_size: int = Field(ge=0)
    """N used for review / first-response sampling (0 = disabled)."""


class RunMeta(_Frozen):
    """How the report was produced (not part of the analysis itself)."""

    tool_version: str
    generated_at: UtcDatetime
    elapsed_seconds: float | None = Field(default=None, ge=0)
    cache_enabled: bool
    sampling_disabled_reason: str | None = None
    rate_limit_remaining: int | None = None
    rate_limit_limit: int | None = None
    """``None`` when every response came from the cache."""


class AnalysisReport(_Frozen):
    """Everything RepoPulse reports about one repository."""

    schema_version: Literal[1] = SCHEMA_VERSION
    repo: Repo
    window: AnalysisWindow
    data: DataCounts
    metrics: RepoMetrics
    health: HealthScore
    meta: RunMeta
    ai_summary: AISummary | None = None
    """AI-written assessment; ``None`` when AI is disabled, skipped or failed."""


class ComparisonReport(_Frozen):
    """JSON document produced by ``repopulse compare``: one report per repository."""

    schema_version: Literal[1] = SCHEMA_VERSION
    reports: list[AnalysisReport]


def build_report(
    snapshot: RepoSnapshot,
    *,
    tool_version: str,
    generated_at: datetime,
    cache_enabled: bool,
    weights: HealthWeights | None = None,
    elapsed_seconds: float | None = None,
    sampling_disabled_reason: str | None = None,
    rate_limit_remaining: int | None = None,
    rate_limit_limit: int | None = None,
) -> AnalysisReport:
    """Compute metrics and the health score for ``snapshot`` and wrap them in a report."""
    metrics = compute_metrics(snapshot)
    return AnalysisReport(
        repo=snapshot.repo,
        window=AnalysisWindow(
            since=snapshot.since, until=snapshot.fetched_at, days=metrics.window_days
        ),
        data=DataCounts(
            commits=len(snapshot.commits),
            pull_requests=len(snapshot.pull_requests),
            merged_pull_requests=sum(1 for pr in snapshot.pull_requests if pr.is_merged),
            issues=len(snapshot.issues),
            contributors=len(snapshot.contributors),
            releases=len(snapshot.releases),
            response_sample_size=snapshot.response_sample_size,
        ),
        metrics=metrics,
        health=health_score(metrics, weights),
        meta=RunMeta(
            tool_version=tool_version,
            generated_at=generated_at,
            elapsed_seconds=elapsed_seconds,
            cache_enabled=cache_enabled,
            sampling_disabled_reason=sampling_disabled_reason,
            rate_limit_remaining=rate_limit_remaining,
            rate_limit_limit=rate_limit_limit,
        ),
    )
