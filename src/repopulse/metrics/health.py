"""0-100 repository health score built from :class:`~repopulse.metrics.models.RepoMetrics`.

Each component maps one metric to ``0..100`` with a piecewise-linear curve: between two
breakpoints the score is interpolated linearly, outside the first/last breakpoint it is
clamped to that breakpoint's score. Breakpoints are the ``*_CURVE`` constants below.

==========================  ======  =============================  ==============================
Component (key)             Weight  Input                          Breakpoints (input -> score)
==========================  ======  =============================  ==============================
``activity``                20      commits / week (average)       0 -> 0, 2 -> 60, >=10 -> 100
``bus_factor``              15      bus factor                     0 -> 0, 1 -> 20, 2 -> 50,
                                                                   3 -> 75, >=5 -> 100
``contributors``            10      active contributors            0 -> 0, 1 -> 20, >=10 -> 100
``pr_merge_time``           15      median hours to merge          <=24 -> 100, 168 -> 60,
                                                                   >=720 -> 0
``pr_review_wait``          10      median hours to first review   <=24 -> 100, >=336 -> 0;
                                                                   x count/(count+pending)
``issue_first_response``    15      median hours to first reply    <=24 -> 100, >=336 -> 0;
                                                                   x count/(count+pending)
``issue_close_rate``        5       closed / opened (non-bot)      0 -> 0, >=1 -> 100
``release_cadence``         10      releases / month               0 -> 0, >=1 -> 100
==========================  ======  =============================  ==============================

Missing vs. bad data:
    A component is *unmeasurable* (``score=None``) only when the window holds nothing to
    measure: no merged and no pending PRs (merge time), no sampled PRs / issues
    (``count == 0 and pending == 0``), or no issues opened (close rate). Its weight is
    then dropped and the remaining weights are re-normalised.
    *Measurable but bad* is scored, not skipped: e.g. every sampled issue is still
    unanswered (``count == 0, pending > 0``) or open PRs exist but none was merged
    -> score ``0``. Activity, bus factor, contributors and releases are always
    measurable (zero commits / authors / releases score ``0``).

Pending penalty (``pr_review_wait`` and ``issue_first_response`` only):
    The median only describes items that already got a response, so a few fast answers
    would hide a large unanswered backlog. When ``count > 0`` the curve score is scaled
    by the answered share of the (still relevant) sample:
    ``s = curve(median) * count / (count + pending)``.
    Example: curve 100, ``count=4``, ``pending=96`` -> ``s = 4.0``. Items closed or merged
    without a response (``unanswered_closed``) are not part of this formula.

Releases:
    ``release_cadence`` scores 0 when no GitHub Release was published in the window.
    This is deliberate (the metric reads GitHub Releases only); projects that ship via
    tags or package registries without GitHub Releases are therefore under-scored here.

Formula:
    ``s_i`` = component score, ``w_i`` = its weight, ``M`` = measurable components.
    ``score = round_half_up(sum_{i in M} w_i * s_i / sum_{i in M} w_i)``
    ``coverage = sum_{i in M} w_i / sum_i w_i``
    When ``sum_{i in M} w_i == 0``: ``score = 0``, ``grade = "F"``, ``coverage = 0``.
    Grade from the integer score: ``>=85 A``, ``>=70 B``, ``>=55 C``, ``>=40 D``, else ``F``.
"""

import math
from collections.abc import Sequence
from itertools import pairwise
from typing import Literal, Self

from pydantic import Field, model_validator

from repopulse.formatting import format_hours
from repopulse.metrics.models import DurationStats, RepoMetrics, _Frozen

Curve = tuple[tuple[float, float], ...]
"""Piecewise-linear breakpoints ``((x, score), ...)`` sorted by ``x`` ascending."""

ACTIVITY_CURVE: Curve = ((0, 0), (2, 60), (10, 100))
BUS_FACTOR_CURVE: Curve = ((0, 0), (1, 20), (2, 50), (3, 75), (5, 100))
CONTRIBUTORS_CURVE: Curve = ((0, 0), (1, 20), (10, 100))
PR_MERGE_TIME_CURVE: Curve = ((24, 100), (168, 60), (720, 0))
PR_REVIEW_WAIT_CURVE: Curve = ((24, 100), (336, 0))
ISSUE_FIRST_RESPONSE_CURVE: Curve = ((24, 100), (336, 0))
ISSUE_CLOSE_RATE_CURVE: Curve = ((0, 0), (1, 100))
RELEASE_CADENCE_CURVE: Curve = ((0, 0), (1, 100))

GRADE_THRESHOLDS: tuple[tuple[int, Literal["A", "B", "C", "D"]], ...] = (
    (85, "A"),
    (70, "B"),
    (55, "C"),
    (40, "D"),
)

Grade = Literal["A", "B", "C", "D", "F"]


def _weight(default: float) -> float:
    return Field(default=default, ge=0, allow_inf_nan=False)


class HealthWeights(_Frozen):
    """Relative weight of each health component (non-negative; defaults sum to 100).

    Only ratios matter: weights are normalised over the measurable components. A weight
    of 0 removes the component from the score. At least one weight must be positive.
    """

    activity: float = _weight(20)
    bus_factor: float = _weight(15)
    contributors: float = _weight(10)
    pr_merge_time: float = _weight(15)
    pr_review_wait: float = _weight(10)
    issue_first_response: float = _weight(15)
    issue_close_rate: float = _weight(5)
    release_cadence: float = _weight(10)

    @model_validator(mode="after")
    def _at_least_one_positive(self) -> Self:
        if not any(w > 0 for w in self.model_dump().values()):
            msg = "at least one health weight must be positive"
            raise ValueError(msg)
        return self


class HealthComponent(_Frozen):
    """One scored component of the health score."""

    key: str
    label: str
    score: float | None = Field(ge=0, le=100)
    """``None`` when the metric could not be measured in the window."""
    weight: float
    """Configured (un-normalised) weight."""
    detail: str
    """Short human-readable explanation of the input value."""


class HealthScore(_Frozen):
    """Overall 0-100 health score with its letter grade and per-component breakdown."""

    score: int = Field(ge=0, le=100)
    grade: Grade
    components: tuple[HealthComponent, ...]
    coverage: float = Field(ge=0, le=1)
    """Share of the total weight that came from measurable components."""


def interpolate(x: float, curve: Sequence[tuple[float, float]]) -> float:
    """Evaluate a piecewise-linear curve at ``x``, clamping outside its range.

    Formula:
        For breakpoints ``(x_0, y_0) ... (x_n, y_n)`` with ``x_0 < ... < x_n``:
        ``f(x) = y_0`` if ``x <= x_0``; ``y_n`` if ``x >= x_n``; otherwise
        ``y_k + (x - x_k) * (y_{k+1} - y_k) / (x_{k+1} - x_k)`` for ``x_k <= x <= x_{k+1}``.
    """
    if x <= curve[0][0]:
        return float(curve[0][1])
    for (x0, y0), (x1, y1) in pairwise(curve):
        if x <= x1:
            return float(y0 + (x - x0) * (y1 - y0) / (x1 - x0))
    return float(curve[-1][1])


def _duration(
    stats: DurationStats,
    curve: Curve,
    verb: str,
    none_yet: str,
    empty: str,
    *,
    penalize_pending: bool = False,
) -> tuple[float | None, str]:
    """Score a duration metric; see the module docstring for the pending rules."""
    word = "waiting" if penalize_pending else "pending"
    if stats.median_hours is not None:
        waiting = f", {stats.pending} {word}" if stats.pending else ""
        detail = f"median {format_hours(stats.median_hours)} {verb} (n={stats.count}{waiting})"
        score = interpolate(stats.median_hours, curve)
        if penalize_pending:
            score *= stats.count / (stats.count + stats.pending)
        return score, detail
    if stats.pending:
        return 0.0, f"{none_yet}; {stats.pending} {word}"
    return None, empty


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def health_score(metrics: RepoMetrics, weights: HealthWeights | None = None) -> HealthScore:
    """Combine the repository metrics into a single 0-100 health score.

    Definition:
        Eight components (see the module docstring table for inputs, breakpoints and
        default weights) are each scored ``0..100`` by a piecewise-linear curve and
        combined as a weighted mean over the measurable ones. Unmeasurable components
        (no data in the window) get ``score=None`` and do not count; measurable-but-bad
        ones score ``0``. Review wait and first response are additionally scaled by
        ``count / (count + pending)`` when ``count > 0`` (pending penalty).

    Formula:
        ``score = round_half_up(sum_M w_i * s_i / sum_M w_i)``,
        ``coverage = sum_M w_i / sum_all w_i`` (``score=0, grade="F", coverage=0`` when
        ``sum_M w_i == 0``). Grades: ``>=85 A, >=70 B, >=55 C, >=40 D, else F``.
    """
    w = weights or HealthWeights()
    m = metrics
    activity = m.commit_activity
    bus = m.bus_factor
    ratio = m.issue_ratio
    rel = m.release_cadence

    merge = _duration(
        m.pr_merge_time,
        PR_MERGE_TIME_CURVE,
        "to merge",
        "no PR merged yet",
        "no pull requests in window",
    )
    review = _duration(
        m.pr_review_wait,
        PR_REVIEW_WAIT_CURVE,
        "to first review",
        "no PR reviewed yet",
        "no sampled pull requests in window",
        penalize_pending=True,
    )
    response = _duration(
        m.issue_first_response,
        ISSUE_FIRST_RESPONSE_CURVE,
        "to first response",
        "no issue answered yet",
        "no sampled issues in window",
        penalize_pending=True,
    )
    close: tuple[float | None, str] = (
        (
            interpolate(ratio.close_rate, ISSUE_CLOSE_RATE_CURVE),
            f"close rate {ratio.close_rate:.2f} ({ratio.closed} closed / {ratio.opened} opened)",
        )
        if ratio.close_rate is not None
        else (None, "no issues opened in window")
    )
    latest = f", latest {rel.latest_tag}" if rel.latest_tag else ""

    raw: tuple[tuple[str, str, float, tuple[float | None, str]], ...] = (
        (
            "activity",
            "Commit activity",
            w.activity,
            (
                interpolate(activity.average_per_week, ACTIVITY_CURVE),
                f"{activity.average_per_week:.1f} commits/week "
                f"({activity.total} over {activity.window_weeks:.1f} weeks)",
            ),
        ),
        (
            "bus_factor",
            "Bus factor",
            w.bus_factor,
            (
                interpolate(bus.value, BUS_FACTOR_CURVE),
                f"bus factor {bus.value} ({_plural(bus.total_commits, 'human commit')})"
                if bus.total_commits
                else "no human commits in window",
            ),
        ),
        (
            "contributors",
            "Active contributors",
            w.contributors,
            (
                interpolate(m.active_contributors.count, CONTRIBUTORS_CURVE),
                _plural(m.active_contributors.count, "active contributor"),
            ),
        ),
        ("pr_merge_time", "PR merge time", w.pr_merge_time, merge),
        ("pr_review_wait", "PR review wait", w.pr_review_wait, review),
        ("issue_first_response", "Issue first response", w.issue_first_response, response),
        ("issue_close_rate", "Issue close rate", w.issue_close_rate, close),
        (
            "release_cadence",
            "Release cadence",
            w.release_cadence,
            (
                interpolate(rel.per_month, RELEASE_CADENCE_CURVE),
                f"{rel.per_month:.2f} releases/month ({rel.count}{latest})"
                if rel.count
                else "no releases in window",
            ),
        ),
    )
    components = tuple(
        HealthComponent(key=key, label=label, score=score, weight=weight, detail=detail)
        for key, label, weight, (score, detail) in raw
    )

    total_weight = sum(c.weight for c in components)
    used = [(c.weight, c.score) for c in components if c.score is not None and c.weight > 0]
    used_weight = sum(weight for weight, _ in used)
    if used_weight == 0:
        return HealthScore(score=0, grade="F", components=components, coverage=0.0)
    mean = sum(weight * score for weight, score in used) / used_weight
    score = math.floor(mean + 0.5)
    return HealthScore(
        score=score,
        grade=grade_for(score),
        components=components,
        coverage=used_weight / total_weight,
    )


def grade_for(score: int) -> Grade:
    """Letter grade for an integer score: ``>=85 A, >=70 B, >=55 C, >=40 D, else F``."""
    for threshold, grade in GRADE_THRESHOLDS:
        if score >= threshold:
            return grade
    return "F"
