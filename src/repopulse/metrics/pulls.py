"""Pull request metrics: merge time and review wait."""

from collections.abc import Iterable
from datetime import datetime

from repopulse.metrics._common import in_window, is_bot_user
from repopulse.metrics.models import DurationStats, SampledDurationStats
from repopulse.metrics.stats import hours_between, summarize_durations
from repopulse.models import PullRequest, PullRequestResponse


def merge_hours(pr: PullRequest, since: datetime, until: datetime) -> float | None:
    """Hours from opening to merging ``pr`` if it counts for :func:`pr_merge_time`, else ``None``.

    Formula:
        ``merged_at - created_at`` (hours) when ``not author.is_bot`` and
        ``since <= merged_at <= until``; otherwise ``None``.
    """
    if is_bot_user(pr.author) or pr.merged_at is None or not in_window(pr.merged_at, since, until):
        return None
    return hours_between(pr.created_at, pr.merged_at)


def pr_merge_time(prs: Iterable[PullRequest], since: datetime, until: datetime) -> DurationStats:
    """Time from opening a pull request to merging it.

    Definition:
        PRs opened by bot accounts (``author.is_bot``, e.g. ``dependabot[bot]``) are
        excluded: they are typically auto-merged and do not reflect maintainer
        responsiveness. PRs whose author is ``None`` (deleted account) are kept.
        For every remaining PR merged inside ``[since, until]`` (by ``merged_at``), the
        time from ``created_at`` to ``merged_at``. Closed-without-merge PRs are ignored.
        ``pending`` counts PRs created inside the window that are still open and not
        drafts (i.e. waiting to be merged).

    Formula:
        ``H = {pr : not author.is_bot}``
        ``d_i = merged_at_i - created_at_i`` (hours) for ``pr_i in H``,
        ``since <= merged_at_i <= until``
        ``median = P50(d)``, ``p90 = P90(d)``
        ``pending = |{pr in H : since <= created_at <= until, state == "open", not draft}|``
    """
    hours: list[float] = []
    pending = 0
    for pr in prs:
        merged = merge_hours(pr, since, until)
        if merged is not None:
            hours.append(merged)
        elif (
            not is_bot_user(pr.author)
            and pr.state == "open"
            and not pr.draft
            and in_window(pr.created_at, since, until)
        ):
            pending += 1
    return summarize_durations(hours, pending=pending)


def pr_review_wait(
    prs: Iterable[PullRequest],
    responses: Iterable[PullRequestResponse],
    since: datetime,
    until: datetime,
) -> SampledDurationStats:
    """Time a pull request waits for its first review (sampled).

    Definition:
        Considers only sampled PRs (those whose number appears in ``responses``) that are
        not drafts, not opened by a bot account (author ``None`` = deleted account is
        kept) and were created inside ``[since, until]``. The wait is the time from
        ``created_at`` to the first review by someone other than the author or a bot.
        Only formal PR reviews (``pulls/{n}/reviews``) count as a response; PR
        conversation comments are not counted.
        A PR without such a review is ``pending`` while it is still open; if it was
        closed or merged without a review it will never get one, so it is counted as
        ``unanswered_closed`` (informational) and excluded from ``count`` and ``pending``.

    Formula:
        ``S = {pr in sample : not draft, not author.is_bot, since <= created_at <= until}``
        ``d_i = first_review_at_i - created_at_i`` (hours) for ``pr_i in S`` with a review
        ``median = P50(d)``, ``p90 = P90(d)``, ``count = |d|``
        ``pending = |{pr in S : no review, state == "open"}|``
        ``unanswered_closed = |{pr in S : no review, state == "closed"}|``
        ``sample_size = |S| = count + pending + unanswered_closed``
    """
    first_review = {r.number: r.first_review_at for r in responses}
    hours: list[float] = []
    pending = unanswered_closed = 0
    for pr in prs:
        if pr.number not in first_review or pr.draft or is_bot_user(pr.author):
            continue
        if not in_window(pr.created_at, since, until):
            continue
        reviewed_at = first_review[pr.number]
        if reviewed_at is not None:
            hours.append(hours_between(pr.created_at, reviewed_at))
        elif pr.state == "open":
            pending += 1
        else:
            unanswered_closed += 1
    stats = summarize_durations(hours, pending=pending)
    return SampledDurationStats(
        **stats.model_dump(),
        sample_size=len(hours) + pending + unanswered_closed,
        unanswered_closed=unanswered_closed,
    )
