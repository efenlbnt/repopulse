"""Small typed factories for building metric-test inputs by hand.

Models are created through their constructors (not ``from_api``) so each test states
exactly the fields that matter for the metric under test.
"""

from datetime import UTC, datetime
from itertools import count
from typing import Literal

from repopulse.models import (
    Commit,
    Contributor,
    Issue,
    IssueResponse,
    PullRequest,
    PullRequestResponse,
    Release,
    User,
)

_seq = count(1)


def dt(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0
) -> datetime:
    """Shorthand for a UTC datetime."""
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def user(login: str, *, bot: bool = False) -> User:
    return User(login=login, type="Bot" if bot else "User")


def commit(
    author: str | None = "alice",
    at: datetime | None = None,
    *,
    email: str | None = None,
    bot: bool = False,
    committed_at: datetime | None = None,
) -> Commit:
    """A commit by GitHub user ``author`` (``None`` = not linked to an account)."""
    authored = at if at is not None else dt(2024, 1, 10, 12)
    if email is None:
        email = f"{author or 'anonymous'}@example.com"
    return Commit(
        sha=f"sha{next(_seq)}",
        author=user(author, bot=bot) if author is not None else None,
        author_name=author or email,
        author_email=email,
        authored_at=authored,
        committed_at=committed_at if committed_at is not None else authored,
        message="change",
    )


def pr(
    number: int,
    created: datetime,
    *,
    merged: datetime | None = None,
    closed: datetime | None = None,
    state: Literal["open", "closed"] | None = None,
    draft: bool = False,
    author: str | None = "alice",
    bot: bool = False,
) -> PullRequest:
    """A PR; ``closed_at`` defaults to ``merged`` and ``state`` is derived from it.

    ``author=None`` models a deleted account; ``bot=True`` makes the author a bot.
    """
    closed_at = closed if closed is not None else merged
    return PullRequest(
        number=number,
        title=f"PR {number}",
        author=user(author, bot=bot) if author is not None else None,
        state=state if state is not None else ("closed" if closed_at else "open"),
        draft=draft,
        created_at=created,
        closed_at=closed_at,
        merged_at=merged,
    )


def issue(
    number: int,
    created: datetime,
    *,
    closed: datetime | None = None,
    state: Literal["open", "closed"] | None = None,
    author: str | None = "alice",
    bot: bool = False,
) -> Issue:
    """An issue; ``state`` is derived from ``closed`` unless given.

    ``author=None`` models a deleted account; ``bot=True`` makes the author a bot.
    """
    return Issue(
        number=number,
        title=f"Issue {number}",
        author=user(author, bot=bot) if author is not None else None,
        state=state if state is not None else ("closed" if closed else "open"),
        created_at=created,
        closed_at=closed,
        comments=0,
        labels=(),
    )


def release(
    tag: str,
    published: datetime | None,
    *,
    draft: bool = False,
    prerelease: bool = False,
) -> Release:
    return Release(
        tag_name=tag, name=None, published_at=published, prerelease=prerelease, draft=draft
    )


def contributor(login: str, contributions: int, *, bot: bool = False) -> Contributor:
    return Contributor(login=login, type="Bot" if bot else "User", contributions=contributions)


def pr_response(number: int, first_review_at: datetime | None) -> PullRequestResponse:
    return PullRequestResponse(number=number, first_review_at=first_review_at)


def issue_response(number: int, first_response_at: datetime | None) -> IssueResponse:
    return IssueResponse(number=number, first_response_at=first_response_at)
