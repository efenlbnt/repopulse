"""Input validation shared by the CLI and the HTTP API (``owner/repo`` names, ``since``)."""

import re
from datetime import UTC, date, datetime

_REPO_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
_RELATIVE_SINCE = re.compile(r"^(\d+)([dw])$")
_DATE_SINCE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MAX_SINCE_DAYS = 36_500
"""Upper bound for relative ``--since`` values (100 years; GitHub is younger than that)."""


def is_valid_repo(value: str) -> bool:
    """Return whether ``value`` is a syntactically valid ``owner/repo`` name."""
    return bool(_REPO_PATTERN.fullmatch(value)) and value.split("/")[1] not in {".", ".."}


def parse_since(value: str, *, today: date) -> int | datetime:
    """Parse a ``--since`` value.

    ``90d`` / ``12w`` return a number of days (the client anchors it to "now");
    ``YYYY-MM-DD`` returns midnight UTC of that date, which must be before ``today``.
    Raises :class:`ValueError` with a user-facing message for anything else.
    """
    text = value.strip().lower()
    if match := _RELATIVE_SINCE.fullmatch(text):
        amount, unit = int(match[1]), match[2]
        days = amount * 7 if unit == "w" else amount
        if days < 1:
            msg = f"{value!r} is an empty window; use at least 1d"
            raise ValueError(msg)
        if days > MAX_SINCE_DAYS:
            msg = f"{value!r} is too long; use at most {MAX_SINCE_DAYS}d"
            raise ValueError(msg)
        return days
    if _DATE_SINCE.fullmatch(text):
        try:
            start = date.fromisoformat(text)
        except ValueError:
            msg = f"{value!r} is not a valid date"
            raise ValueError(msg) from None
        if start >= today:
            msg = f"{value!r} must be before today ({today.isoformat()}, UTC)"
            raise ValueError(msg)
        return datetime(start.year, start.month, start.day, tzinfo=UTC)
    msg = f"expected e.g. '90d', '12w' or 'YYYY-MM-DD', got {value!r}"
    raise ValueError(msg)
