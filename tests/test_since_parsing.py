"""Tests for ``--since`` parsing (``90d`` / ``12w`` / ``YYYY-MM-DD``)."""

from datetime import UTC, date, datetime, timedelta

import pytest
from typer.testing import CliRunner

from repopulse.cli import app
from repopulse.validation import parse_since

TODAY = date(2026, 11, 30)
runner = CliRunner()


@pytest.mark.parametrize(
    ("value", "days"),
    [("90d", 90), ("1d", 1), ("12w", 84), ("1w", 7), (" 30D ", 30), ("365d", 365)],
)
def test_relative_values_return_days(value: str, days: int) -> None:
    assert parse_since(value, today=TODAY) == days


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-09-01", datetime(2026, 9, 1, tzinfo=UTC)),
        ("2026-11-29", datetime(2026, 11, 29, tzinfo=UTC)),  # yesterday is the latest allowed
        ("2020-02-29", datetime(2020, 2, 29, tzinfo=UTC)),
    ],
)
def test_dates_return_utc_midnight(value: str, expected: datetime) -> None:
    assert parse_since(value, today=TODAY) == expected


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("0d", "empty window"),
        ("0w", "empty window"),
        ("90", "expected e.g."),
        ("-5d", "expected e.g."),
        ("3m", "expected e.g."),
        ("1.5w", "expected e.g."),
        ("", "expected e.g."),
        ("20260901", "expected e.g."),
        ("2026-9-1", "expected e.g."),
        ("2026-02-30", "not a valid date"),
        ("2026-11-30", "must be before today"),
        ("2027-01-01", "must be before today"),
    ],
)
def test_invalid_values_raise_value_error(value: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_since(value, today=TODAY)


@pytest.mark.parametrize("command", [["analyze", "acme/rocket"], ["compare", "a/b", "c/d"]])
@pytest.mark.parametrize("value", ["soon", "0d", "2026-13-01"])
def test_cli_rejects_invalid_since_with_usage_error(command: list[str], value: str) -> None:
    result = runner.invoke(app, [*command, "--since", value])

    assert result.exit_code == 2
    assert "Invalid value for '--since'" in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize("offset", [0, 1])
def test_cli_rejects_today_and_future_dates(offset: int) -> None:
    day = datetime.now(UTC).date() + timedelta(days=offset)

    result = runner.invoke(app, ["analyze", "acme/rocket", "--since", day.isoformat()])

    assert result.exit_code == 2
    assert "must be before today" in " ".join(result.output.split())


@pytest.mark.parametrize("value", ["36501d", "5215w", "999999999d"])
def test_overlong_relative_window_is_rejected(value: str) -> None:
    # 36_500 days (MAX_SINCE_DAYS) is the upper bound; beyond it datetime arithmetic overflows.
    with pytest.raises(ValueError, match="too long"):
        parse_since(value, today=date(2026, 11, 30))


def test_cli_rejects_overlong_since_with_usage_error() -> None:
    result = CliRunner().invoke(app, ["analyze", "acme/rocket", "--since", "999999999d"])

    assert result.exit_code == 2
    assert "too long" in " ".join(result.output.split())
