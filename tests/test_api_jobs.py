"""Tests for the API's in-memory job store (TTL, deduplication keys, concurrency, shutdown)."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import cast

import pytest

from repopulse.api.jobs import JobStore
from repopulse.api.models import JobStatus
from repopulse.report import AnalysisReport

# The store never looks inside the report, so a sentinel is enough here (the API tests
# use a real one).
REPORT = cast(AnalysisReport, object())
TTL = 100.0

type Drain = Callable[[], Awaitable[None]]


class FakeClock:
    """Monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Gate:
    """Runner that blocks until :attr:`release` is set; records start and cancellation."""

    def __init__(self, error: Exception | None = None) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = False
        self.error = error

    async def __call__(self) -> AnalysisReport:
        self.started.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        if self.error is not None:
            raise self.error
        return REPORT


def done_gate(error: Exception | None = None) -> Gate:
    gate = Gate(error)
    gate.release.set()
    return gate


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store(clock: FakeClock) -> JobStore:
    return JobStore(ttl_seconds=TTL, max_concurrent=2, clock=clock)


async def test_job_goes_from_pending_to_running_to_done(
    store: JobStore, clock: FakeClock, drain_tasks: Drain
) -> None:
    gate = Gate()

    job = store.start("acme", "rocket", 90, gate)
    assert (job.status, job.report, job.finished_at) == (JobStatus.PENDING, None, None)

    await gate.started.wait()
    assert (job.status, job.finished_at) == (JobStatus.RUNNING, None)

    clock.now = 42.0
    gate.release.set()
    await drain_tasks()
    assert job.status is JobStatus.DONE
    assert job.report is REPORT
    assert job.error is None
    assert job.finished_at == 42.0


async def test_failed_job_keeps_a_safe_error(store: JobStore, drain_tasks: Drain) -> None:
    job = store.start("acme", "rocket", 90, done_gate(RuntimeError("secret ghp_token")))
    await drain_tasks()

    assert job.status is JobStatus.FAILED
    assert job.report is None
    assert job.error is not None
    assert job.error.status_code == 500
    assert "secret" not in job.error.detail
    assert job.finished_at is not None


async def test_find_and_get(store: JobStore, drain_tasks: Drain) -> None:
    job = store.start("acme", "rocket", 90, done_gate())

    assert store.get(job.id) is job
    assert store.get("unknown") is None
    assert store.find("ACME", "Rocket", 90) is job  # owner/repo are case-insensitive
    assert store.find("acme", "rocket", 30) is None  # the window is part of the key
    assert store.find("acme", "other", 90) is None
    await drain_tasks()


async def test_finished_jobs_expire_after_the_ttl(
    store: JobStore, clock: FakeClock, drain_tasks: Drain
) -> None:
    done = store.start("acme", "rocket", 90, done_gate())
    failed = store.start("acme", "broken", 90, done_gate(RuntimeError("boom")))
    await drain_tasks()

    clock.now = TTL - 0.5
    assert store.get(done.id) is done
    assert store.find("acme", "broken", 90) is failed

    clock.now = TTL
    assert store.get(done.id) is None
    assert store.get(failed.id) is None
    assert store.find("acme", "rocket", 90) is None
    assert store.find("acme", "broken", 90) is None


async def test_unfinished_jobs_never_expire(
    store: JobStore, clock: FakeClock, drain_tasks: Drain
) -> None:
    gate = Gate()
    job = store.start("acme", "rocket", 90, gate)
    await gate.started.wait()

    clock.now = TTL * 1000
    assert store.get(job.id) is job
    assert store.find("acme", "rocket", 90) is job

    gate.release.set()
    await drain_tasks()


async def test_forget_detaches_the_key_but_keeps_the_job(
    store: JobStore, clock: FakeClock, drain_tasks: Drain
) -> None:
    old = store.start("acme", "rocket", 90, done_gate(RuntimeError("boom")))
    await drain_tasks()  # old finished at t=0

    store.forget(old)
    assert store.find("acme", "rocket", 90) is None
    assert store.get(old.id) is old

    clock.now = TTL / 2
    new = store.start("acme", "rocket", 90, done_gate())
    await drain_tasks()  # new finished at t=TTL/2
    assert store.find("acme", "rocket", 90) is new

    store.forget(old)  # a stale job must not detach its successor
    clock.now = TTL  # old expires, new does not
    assert store.get(old.id) is None
    assert store.find("acme", "rocket", 90) is new


async def test_at_most_max_concurrent_jobs_run(store: JobStore, drain_tasks: Drain) -> None:
    gates = first, second, third = Gate(), Gate(), Gate()
    jobs = [store.start("acme", f"repo{i}", 90, gate) for i, gate in enumerate(gates)]

    await first.started.wait()
    await second.started.wait()
    assert [job.status for job in jobs] == [JobStatus.RUNNING, JobStatus.RUNNING, JobStatus.PENDING]
    assert not third.started.is_set()

    first.release.set()
    await third.started.wait()
    assert [job.status for job in jobs] == [JobStatus.DONE, JobStatus.RUNNING, JobStatus.RUNNING]

    second.release.set()
    third.release.set()
    await drain_tasks()
    assert all(job.status is JobStatus.DONE for job in jobs)


async def test_aclose_cancels_running_and_pending_jobs(clock: FakeClock) -> None:
    store = JobStore(ttl_seconds=TTL, max_concurrent=1, clock=clock)
    running, pending = Gate(), Gate()
    running_job = store.start("acme", "rocket", 90, running)
    pending_job = store.start("acme", "other", 90, pending)
    await running.started.wait()

    await store.aclose()

    assert running.cancelled
    assert not pending.started.is_set()
    assert running_job.report is None and pending_job.report is None
    assert running_job.finished_at is not None and pending_job.finished_at is not None
    assert asyncio.all_tasks() == {asyncio.current_task()}


async def test_aclose_without_jobs_is_a_no_op(store: JobStore) -> None:
    await store.aclose()
