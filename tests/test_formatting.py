"""Tests for the shared formatting helpers."""

import pytest

from repopulse.formatting import format_hours


@pytest.mark.parametrize(
    ("hours", "expected"),
    [
        (None, "—"),
        (0.0, "0m"),
        (38 / 60, "38m"),
        (0.999, "60m"),
        (1.0, "1.0h"),
        (5.6, "5.6h"),
        (23.9, "23.9h"),
        (24.0, "1.0d"),
        (3.2 * 24, "3.2d"),
        (400 * 24, "400.0d"),
    ],
)
def test_format_hours(hours: float | None, expected: str) -> None:
    assert format_hours(hours) == expected
