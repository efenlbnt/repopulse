"""Internal helpers shared by metric modules."""

from collections.abc import Iterable
from datetime import datetime

from repopulse.models import Commit, User


def in_window(moment: datetime | None, since: datetime, until: datetime) -> bool:
    """True if ``moment`` lies in the closed interval ``[since, until]``."""
    return moment is not None and since <= moment <= until


def author_key(commit: Commit) -> str:
    """Identity of a commit author: GitHub login if linked, else the lower-cased e-mail."""
    return commit.author.login if commit.author is not None else commit.author_email.lower()


def is_bot_user(user: User | None) -> bool:
    """True if ``user`` is a bot account; ``None`` (deleted / unlinked account) is not."""
    return user is not None and user.is_bot


def is_bot_commit(commit: Commit) -> bool:
    """True if the commit's linked GitHub account is a bot."""
    return is_bot_user(commit.author)


def human_commits_in_window(
    commits: Iterable[Commit], since: datetime, until: datetime
) -> list[Commit]:
    """Non-bot commits whose ``authored_at`` lies in ``[since, until]``."""
    return [c for c in commits if not is_bot_commit(c) and in_window(c.authored_at, since, until)]


def rank_by_count(counts: dict[str, int]) -> list[tuple[str, int]]:
    """Sort ``(key, count)`` pairs by count descending, then key ascending."""
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
