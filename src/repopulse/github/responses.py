"""Pure helpers for the PR-review / issue-first-response sample (no I/O).

The client fetches ``GET .../pulls/{n}/reviews`` and ``GET .../issues/{n}/comments`` for the
most recent pull requests and issues; these helpers pick the sample and find the first
"external" response in one page of results.
"""

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any, Literal

from repopulse.models import Issue, PullRequest, User

MAX_RESPONSE_PAGES = 3
"""Pages (of 100) read per PR/issue when looking for the first external response.

Both endpoints return items oldest first, so the first external response is almost always
on page 1. If none is found within this many pages the item is reported as having no
response (``None``); this bounds the cost of very long, author/bot-only threads.
"""


def most_recent[T: (PullRequest, Issue)](items: Iterable[T], sample_size: int) -> list[T]:
    """The ``sample_size`` items with the latest ``created_at`` (newest first).

    Ties are broken by the higher number so the selection is deterministic.
    """
    ordered = sorted(items, key=lambda item: (item.created_at, item.number), reverse=True)
    return ordered[:sample_size]


def _is_external(user_data: dict[str, Any] | None, author_login: str | None) -> bool:
    """True if the user is neither the item's author nor a bot.

    A ``null`` user (account removed) counts as external: it was a human other than the
    author as far as we can tell.
    """
    if user_data is None:
        return True
    user = User.from_api(user_data)
    return not user.is_bot and user.login != author_login


def first_external_at(
    items: Sequence[dict[str, Any]],
    author_login: str | None,
    field: Literal["submitted_at", "created_at"],
) -> datetime | None:
    """Earliest ``field`` timestamp among items written by an external user.

    Items whose ``field`` is missing or ``null`` (pending reviews have no ``submitted_at``)
    are skipped. Raises ``KeyError`` / ``ValueError`` on malformed items.
    """
    found: datetime | None = None
    for item in items:
        raw = item.get(field)
        if raw is None or not _is_external(item.get("user"), author_login):
            continue
        at = datetime.fromisoformat(raw)
        if found is None or at < found:
            found = at
    return found
