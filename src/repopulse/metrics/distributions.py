"""Distribution metrics behind the report charts: fixed-bucket histograms and author shares."""

from collections import Counter
from collections.abc import Iterable
from datetime import datetime

from repopulse.metrics._common import (
    author_key,
    in_window,
    is_bot_commit,
    is_bot_user,
    rank_by_count,
)
from repopulse.metrics.models import AuthorShare, CommitAuthorDistribution, HistogramBucket
from repopulse.metrics.pulls import merge_hours
from repopulse.metrics.stats import hours_between
from repopulse.models import Commit, Issue, PullRequest

Buckets = tuple[tuple[float, float | None, str], ...]
"""``(lower_hours, upper_hours, label)`` per bucket; ``upper_hours=None`` is open-ended."""

PR_MERGE_TIME_BUCKETS: Buckets = (
    (0, 1, "<1h"),
    (1, 4, "1-4h"),
    (4, 24, "4-24h"),
    (24, 72, "1-3d"),
    (72, 168, "3-7d"),
    (168, 720, "7-30d"),
    (720, None, "30d+"),
)
OPEN_ISSUE_AGE_BUCKETS: Buckets = (
    (0, 24, "<1d"),
    (24, 168, "1-7d"),
    (168, 720, "7-30d"),
    (720, 2160, "30-90d"),
    (2160, None, "90d+"),
)
TOP_AUTHORS = 10
"""Authors listed individually by :func:`commit_author_distribution`."""


def _histogram(hours: Iterable[float], buckets: Buckets) -> tuple[HistogramBucket, ...]:
    """Count non-negative ``hours`` into ``buckets`` (lower bound inclusive, upper exclusive)."""
    counts = [0] * len(buckets)
    for value in hours:
        index = next(i for i, (_, upper, _) in enumerate(buckets) if upper is None or value < upper)
        counts[index] += 1
    return tuple(
        HistogramBucket(label=label, lower_hours=lower, upper_hours=upper, count=n)
        for (lower, upper, label), n in zip(buckets, counts, strict=True)
    )


def pr_merge_time_histogram(
    prs: Iterable[PullRequest], since: datetime, until: datetime
) -> tuple[HistogramBucket, ...]:
    """Histogram of the time from opening a pull request to merging it.

    Definition:
        Exactly the PRs measured by :func:`~repopulse.metrics.pr_merge_time` (non-bot
        authors, ``merged_at`` inside ``[since, until]``), so the bucket counts add up to
        ``pr_merge_time.count``. Buckets are fixed: ``<1h, 1-4h, 4-24h, 1-3d, 3-7d,
        7-30d, 30d+``; every bucket is returned, also when empty.

    Formula:
        ``d_i = merged_at_i - created_at_i`` (hours);
        ``count_b = |{i : lower_b <= d_i < upper_b}|`` (``upper_b = inf`` for ``30d+``).
    """
    merged = (merge_hours(pr, since, until) for pr in prs)
    return _histogram((h for h in merged if h is not None), PR_MERGE_TIME_BUCKETS)


def open_issue_age_histogram(
    issues: Iterable[Issue], since: datetime, until: datetime
) -> tuple[HistogramBucket, ...]:
    """Age, at the end of the window, of the issues that are still open.

    Definition:
        The same issues as :attr:`~repopulse.metrics.IssueRatio.still_open`: opened inside
        ``[since, until]``, still open and not opened by a bot account (author ``None`` =
        deleted account is kept), so the bucket counts add up to
        ``issue_ratio.still_open``. Issues opened before ``since`` are
        not part of the snapshot (the client only fetches issues created or closed in
        the window), so ages are bounded by the window length. Buckets are fixed:
        ``<1d, 1-7d, 7-30d, 30-90d, 90d+``; every bucket is returned, also when empty.

    Formula:
        ``O = {issue : not author.is_bot, since <= created_at <= until, state == "open"}``
        ``age_i = until - created_at_i`` (hours) for ``issue_i in O``;
        ``count_b = |{i : lower_b <= age_i < upper_b}|`` (``upper_b = inf`` for ``90d+``).
    """
    ages = (
        hours_between(issue.created_at, until)
        for issue in issues
        if issue.state == "open"
        and not is_bot_user(issue.author)
        and in_window(issue.created_at, since, until)
    )
    return _histogram(ages, OPEN_ISSUE_AGE_BUCKETS)


def commit_author_distribution(commits: Iterable[Commit]) -> CommitAuthorDistribution:
    """Share of the human commits per author: the top authors plus "others".

    Definition:
        Non-bot commits of the given set (the engine passes the analysis window, as for
        :func:`~repopulse.metrics.bus_factor`) counted per author key (login, else the
        lower-cased e-mail). The :data:`TOP_AUTHORS` most prolific authors are listed
        individually (ties alphabetically); the rest are summed into ``other_authors`` /
        ``other_commits``.

    Formula:
        Sort authors by commits ``n_1 >= n_2 >= ...``, ``N = sum_i n_i``;
        ``top = [(author_i, n_i, n_i / N) for i <= 10]``,
        ``other_authors = max(k - 10, 0)`` for ``k`` authors,
        ``other_commits = N - sum_{i <= 10} n_i``, ``total_commits = N``.
    """
    ranked = rank_by_count(Counter(author_key(c) for c in commits if not is_bot_commit(c)))
    total = sum(n for _, n in ranked)
    top = ranked[:TOP_AUTHORS]
    rest = ranked[TOP_AUTHORS:]
    return CommitAuthorDistribution(
        top=tuple(AuthorShare(author=a, commits=n, share=n / total) for a, n in top),
        other_authors=len(rest),
        other_commits=sum(n for _, n in rest),
        total_commits=total,
    )
