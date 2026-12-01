"""Contributor metrics: active contributors, bus factor and new contributors."""

from collections import Counter
from collections.abc import Iterable
from datetime import datetime

from repopulse.metrics._common import (
    author_key,
    human_commits_in_window,
    is_bot_commit,
    rank_by_count,
)
from repopulse.metrics.models import (
    ActiveContributors,
    AuthorShare,
    BusFactor,
    NewContributors,
)
from repopulse.models import Commit, Contributor


def active_contributors(
    commits: Iterable[Commit], since: datetime, until: datetime
) -> ActiveContributors:
    """Count distinct human commit authors in the window.

    Definition:
        A contributor is *active* if they authored at least one commit with
        ``authored_at`` in ``[since, until]``. Identity is the GitHub login when the commit
        is linked to an account, otherwise the lower-cased author e-mail. Bot accounts
        (``type == "Bot"`` or a ``[bot]`` login suffix) are excluded.
        Because e-mail-only authors are included, ``count`` can be larger than
        ``new_contributor_ratio().active``, which counts login-linked authors only.

    Formula:
        ``count = |{author_key(c) : c in window, not bot(c)}|``
        ``logins`` is sorted by commits in the window (descending), ties alphabetically.
    """
    counts = Counter(author_key(c) for c in human_commits_in_window(commits, since, until))
    ranked = rank_by_count(counts)
    return ActiveContributors(count=len(ranked), logins=tuple(key for key, _ in ranked))


BUS_FACTOR_THRESHOLD = 0.5
"""Default share of the commits the bus-factor authors must reach together."""


def bus_factor(commits: Iterable[Commit], threshold: float = BUS_FACTOR_THRESHOLD) -> BusFactor:
    """Smallest number of authors responsible for ``threshold`` of all human commits.

    Definition:
        The minimum number of people who, taken from the most to the least prolific,
        together authored at least ``threshold`` (default 50 %) of the given non-bot
        commits. A low value means knowledge is concentrated in few people. The caller
        chooses the commit set (the engine passes the analysis window). Ties in commit
        count are broken alphabetically by author key.

    Formula:
        Sort authors by commits ``n_1 >= n_2 >= ...``, ``N = sum_i n_i``;
        ``bus_factor = min{k : (n_1 + ... + n_k) / N >= threshold}`` (0 when ``N == 0``).
        ``share_i = n_i / N``; ``top_authors`` holds the first ``bus_factor`` authors.

    Raises:
        ValueError: if ``threshold`` is not in ``(0, 1]``.
    """
    if not 0 < threshold <= 1:
        msg = f"threshold must be in (0, 1], got {threshold}"
        raise ValueError(msg)
    counts = Counter(author_key(c) for c in commits if not is_bot_commit(c))
    total = sum(counts.values())
    top: list[AuthorShare] = []
    cumulative = 0
    for author, n in rank_by_count(counts):
        if total and cumulative / total >= threshold:
            break
        cumulative += n
        top.append(AuthorShare(author=author, commits=n, share=n / total))
    return BusFactor(value=len(top), total_commits=total, top_authors=tuple(top))


def new_contributor_ratio(
    commits: Iterable[Commit],
    contributors: Iterable[Contributor],
    since: datetime,
    until: datetime,
) -> NewContributors:
    """Share of active contributors whose entire history lies inside the window.

    Definition:
        Approximation (GitHub has no "first contribution date" API): an active,
        non-bot contributor *with a GitHub login* is **new** when their all-time
        ``contributions`` count from the contributors endpoint is not greater than
        their number of commits in ``[since, until]`` — i.e. all their known commits
        happened in this window. People missing from ``contributors`` (the API caps the
        list at 500, or returns nothing for very large repos) are never counted as new.
        Authors identified only by e-mail are excluded from ``active`` here, so
        ``NewContributors.active`` counts login-linked authors only and can be smaller
        than ``active_contributors().count`` (which also counts e-mail identities).
        When the ``contributors`` list is empty the result is ``new = 0``,
        ``ratio = None``.

    Formula:
        ``A = {login : >=1 non-bot commit in window}``, ``w(l)`` = window commits of ``l``
        ``new = |{l in A : l in contributors and contributions(l) <= w(l)}|``
        ``ratio = new / |A|`` (``None`` when ``|A| == 0`` or ``contributors`` is empty).
        ``logins`` (the new ones) are sorted by window commits desc, ties alphabetically.
    """
    window_counts = Counter(
        c.author.login
        for c in human_commits_in_window(commits, since, until)
        if c.author is not None
    )
    all_time = {c.login: c.contributions for c in contributors}
    active = len(window_counts)
    if not all_time:
        return NewContributors(new=0, active=active, ratio=None, logins=())
    new = [
        login
        for login, n in rank_by_count(window_counts)
        if login in all_time and all_time[login] <= n
    ]
    ratio = len(new) / active if active else None
    return NewContributors(new=len(new), active=active, ratio=ratio, logins=tuple(new))
