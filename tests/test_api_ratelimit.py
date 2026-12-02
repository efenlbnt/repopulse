"""Tests for the API's per-client sliding-window rate limiter."""

import pytest

from repopulse.api.ratelimit import RateLimiter


class FakeClock:
    """Monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def test_allows_up_to_the_limit_then_returns_the_wait(clock: FakeClock) -> None:
    limiter = RateLimiter(2, 60, clock=clock)

    assert limiter.hit("1.1.1.1") is None
    clock.now += 10
    assert limiter.hit("1.1.1.1") is None
    clock.now += 5

    assert limiter.hit("1.1.1.1") == pytest.approx(45)  # first hit leaves the window in 45 s


def test_window_slides_with_the_oldest_hit(clock: FakeClock) -> None:
    limiter = RateLimiter(2, 60, clock=clock)
    limiter.hit("ip")  # t=0
    clock.now += 30
    limiter.hit("ip")  # t=30

    clock.now += 29  # t=59
    assert limiter.hit("ip") == pytest.approx(1)
    clock.now += 1  # t=60: the t=0 hit has left the window
    assert limiter.hit("ip") is None
    clock.now += 1  # t=61: hits at 30 and 60 remain
    assert limiter.hit("ip") == pytest.approx(29)


def test_rejected_hits_are_not_recorded(clock: FakeClock) -> None:
    limiter = RateLimiter(1, 60, clock=clock)
    limiter.hit("ip")
    for _ in range(5):
        clock.now += 10
        assert limiter.hit("ip") is not None

    clock.now += 10  # 60 s after the only recorded hit
    assert limiter.hit("ip") is None


def test_check_reports_the_wait_without_recording_a_hit(clock: FakeClock) -> None:
    limiter = RateLimiter(1, 60, clock=clock)

    assert limiter.check("ip") is None
    assert limiter.check("ip") is None  # nothing recorded
    assert limiter.hit("ip") is None
    clock.now += 15
    assert limiter.check("ip") == pytest.approx(45)
    assert limiter.hit("ip") == pytest.approx(45)


def test_keys_are_limited_independently(clock: FakeClock) -> None:
    limiter = RateLimiter(1, 60, clock=clock)

    assert limiter.hit("a") is None
    assert limiter.hit("b") is None
    assert limiter.hit("a") is not None


def test_idle_keys_are_dropped_once_per_window(clock: FakeClock) -> None:
    limiter = RateLimiter(5, 60, clock=clock)
    limiter.hit("idle")
    clock.now += 30
    limiter.hit("active")

    clock.now += 29  # less than a window since construction: no sweep yet
    limiter.hit("active")
    assert set(limiter._hits) == {"idle", "active"}

    clock.now += 1  # a full window: "idle" has no hit in the last 60 s
    limiter.hit("active")
    assert set(limiter._hits) == {"active"}

    clock.now += 61  # next sweep: "active" went idle too; only the new key remains
    limiter.hit("new")
    assert set(limiter._hits) == {"new"}
