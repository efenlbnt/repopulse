"""Tests for the shared formatting helpers."""

import pytest

from repopulse.formatting import format_hours, format_size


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


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0 B"),
        (999, "999 B"),
        (1000, "1.0 kB"),
        (1234, "1.2 kB"),
        (999_949, "999.9 kB"),
        (999_950, "1.0 MB"),
        (999_999, "1.0 MB"),
        (1_000_000, "1.0 MB"),
        (12_345_678, "12.3 MB"),
    ],
)
def test_format_size_uses_decimal_units(size: int, expected: str) -> None:
    assert format_size(size) == expected
