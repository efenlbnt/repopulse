"""Tests for the versioned AI summary prompt (:mod:`repopulse.ai.prompts`).

The system prompt is snapshotted. Regenerate after an intended change with::

    uv run pytest tests/test_ai_prompts.py --snapshot-update
"""

import json
from datetime import datetime, timedelta
from typing import Any

import pytest
from syrupy.assertion import SnapshotAssertion
from syrupy.extensions.single_file import SingleFileSnapshotExtension, WriteMode

from repopulse.ai.prompts import PROMPT_VERSION, SYSTEM_PROMPT, build_user_prompt
from repopulse.models import Repo, RepoSnapshot
from repopulse.report import AnalysisReport, build_report
from tests.metrics_factories import (
    commit,
    contributor,
    dt,
    issue,
    issue_response,
    pr,
    pr_response,
    release,
)

SINCE = dt(2026, 9, 2)
UNTIL = dt(2026, 12, 1)
H = timedelta(hours=1)
ALICE, BOB = "alice-login-xyz", "bob-login-xyz"
RAW_SHA = "deadbeefcafe0123"
RAW_MESSAGE = "Fix the flux capacitor overflow"


class TextSnapshotExtension(SingleFileSnapshotExtension):
    """One plain ``.txt`` file per snapshot: readable diffs of the prompt."""

    _write_mode = WriteMode.TEXT
    file_extension = "txt"


def _repo(*, pushed_at: datetime | None) -> Repo:
    return Repo(
        full_name="acme/rocket",
        description=None if pushed_at is None else "Rockets & friends",
        default_branch="main",
        stargazers_count=12345,
        forks_count=678,
        open_issues_count=4,
        created_at=dt(2020, 1, 1),
        pushed_at=pushed_at,
        archived=False,
        language=None if pushed_at is None else "Python",
        license_spdx_id=None if pushed_at is None else "MIT",
    )


def _full_report(*, generated_at: datetime = UNTIL, elapsed_seconds: float = 1.5) -> AnalysisReport:
    """Commits, PRs, issues, releases and response samples by two named authors."""
    raw = commit(ALICE, SINCE + 3 * 24 * H).model_copy(
        update={"sha": RAW_SHA, "message": RAW_MESSAGE}
    )
    snapshot = RepoSnapshot(
        repo=_repo(pushed_at=UNTIL),
        since=SINCE,
        fetched_at=UNTIL,
        commits=(
            raw,
            commit(ALICE, SINCE + 10 * 24 * H),
            commit(BOB, SINCE + 40 * 24 * H),
            commit(ALICE, SINCE + 80 * 24 * H),
        ),
        pull_requests=(
            pr(1, dt(2026, 10, 1), merged=dt(2026, 10, 1) + 5.25 * H, author=BOB),
            pr(2, dt(2026, 11, 20), author=BOB),
        ),
        issues=(
            issue(10, dt(2026, 10, 2), closed=dt(2026, 10, 4), author=ALICE),
            issue(11, dt(2026, 11, 25), author=BOB),
        ),
        contributors=(contributor(ALICE, 50), contributor(BOB, 3)),
        releases=(release("v1.0.0", dt(2026, 9, 20)), release("v1.1.0", dt(2026, 11, 1))),
        pr_responses=(pr_response(1, dt(2026, 10, 1) + 0.5 * H),),
        issue_responses=(issue_response(10, dt(2026, 10, 2) + 3 * H),),
        response_sample_size=30,
    )
    return build_report(
        snapshot,
        tool_version="0.0.0",
        generated_at=generated_at,
        cache_enabled=True,
        elapsed_seconds=elapsed_seconds,
        rate_limit_remaining=4870,
        rate_limit_limit=5000,
    )


def _empty_report() -> AnalysisReport:
    """Nothing happened in the window and the repo was never pushed to."""
    snapshot = RepoSnapshot(repo=_repo(pushed_at=None), since=SINCE, fetched_at=UNTIL)
    return build_report(snapshot, tool_version="0.0.0", generated_at=UNTIL, cache_enabled=True)


def _prompt_data(prompt: str) -> Any:
    header, _, body = prompt.partition("\n\n")
    assert header == "Metrics for acme/rocket:"
    return json.loads(body)


@pytest.fixture(scope="module")
def full_prompt() -> str:
    return build_user_prompt(_full_report())


# --- determinism ---------------------------------------------------------------------------


def test_same_report_gives_the_same_prompt(full_prompt: str) -> None:
    report = _full_report()

    assert build_user_prompt(report) == build_user_prompt(report) == full_prompt


def test_prompt_ignores_run_metadata(full_prompt: str) -> None:
    # A later run of the same data (other clock, other timing, other cache state) must send
    # the same request; otherwise prompt caching and reproducibility break.
    later = _full_report(generated_at=dt(2027, 3, 1, 13, 37), elapsed_seconds=99.9)

    assert build_user_prompt(later) == full_prompt
    assert "2027" not in full_prompt
    assert "elapsed" not in full_prompt
    assert "rate_limit" not in full_prompt


def test_prompt_survives_a_json_round_trip(full_prompt: str) -> None:
    report = AnalysisReport.model_validate_json(_full_report().model_dump_json())

    assert build_user_prompt(report) == full_prompt


def test_prompt_keys_have_a_fixed_order(full_prompt: str) -> None:
    data = _prompt_data(full_prompt)

    assert list(data) == ["repository", "window", "data_counts", "health", "metrics"]
    assert list(data["metrics"]) == [
        "commits",
        "active_contributors",
        "new_contributors",
        "bus_factor",
        "pr_merge_time",
        "pr_review_wait",
        "issue_first_response",
        "issues",
        "releases",
    ]


# --- content -------------------------------------------------------------------------------


def test_prompt_contains_the_metrics(full_prompt: str) -> None:
    metrics = _prompt_data(full_prompt)["metrics"]

    assert metrics["commits"]["total"] == 4
    assert metrics["active_contributors"] == 2
    assert metrics["bus_factor"]["top_author_commit_shares"] == [0.75]
    assert metrics["pr_merge_time"]["median_hours"] == 5.2  # rounded to one decimal
    assert metrics["releases"]["latest_tag"] == "v1.1.0"
    assert metrics["releases"]["latest_published"] == "2026-11-01"


@pytest.mark.parametrize(
    "raw",
    [ALICE, BOB, RAW_SHA, RAW_MESSAGE, "PR 1", "Issue 10", "@example.com"],
    ids=["login-a", "login-b", "sha", "commit-message", "pr-title", "issue-title", "email"],
)
def test_prompt_has_no_logins_or_raw_data(full_prompt: str, raw: str) -> None:
    assert raw not in full_prompt


@pytest.mark.parametrize(
    "key", ["distributions", "lower_hours", "commit_authors", "weeks", "week_start", "logins"]
)
def test_prompt_has_no_distributions_or_series(full_prompt: str, key: str) -> None:
    assert f'"{key}"' not in full_prompt


def test_unmeasured_values_are_sent_as_null() -> None:
    prompt = build_user_prompt(_empty_report())
    data = _prompt_data(prompt)

    assert data["repository"]["last_push"] is None
    assert data["repository"]["license"] is None
    assert data["metrics"]["pr_merge_time"]["median_hours"] is None
    assert data["metrics"]["issues"]["close_rate"] is None
    assert data["metrics"]["releases"]["median_days_between"] is None
    assert data["metrics"]["releases"]["latest_published"] is None
    assert '"median_hours": null' in prompt
    assert "None" not in prompt


# --- system prompt -------------------------------------------------------------------------


def test_system_prompt_snapshot(snapshot: SnapshotAssertion) -> None:
    # Every summary stores PROMPT_VERSION. If this snapshot changes (wording of the system
    # prompt, or the data layout of ``build_user_prompt``), bump PROMPT_VERSION in
    # src/repopulse/ai/prompts.py in the same change. The version is part of the snapshot,
    # so the diff shows whether it was bumped.
    text = f"PROMPT_VERSION = {PROMPT_VERSION!r}\n\n{SYSTEM_PROMPT}\n"

    assert text == snapshot.use_extension(TextSnapshotExtension)


def test_user_prompt_snapshot(snapshot: SnapshotAssertion) -> None:
    # The data layout sent to the model is part of the prompt: if this snapshot changes,
    # bump PROMPT_VERSION as well (see test_system_prompt_snapshot).
    assert build_user_prompt(_full_report()) == snapshot.use_extension(TextSnapshotExtension)
