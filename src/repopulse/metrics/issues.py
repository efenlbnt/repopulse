"""Issue metrics: first response time and open/close ratio."""

from collections.abc import Iterable
from datetime import datetime

from repopulse.metrics._common import in_window, is_bot_user
from repopulse.metrics.models import IssueRatio, SampledDurationStats
from repopulse.metrics.stats import hours_between, summarize_durations
from repopulse.models import Issue, IssueResponse


def issue_first_response(
    issues: Iterable[Issue],
    responses: Iterable[IssueResponse],
    since: datetime,
    until: datetime,
) -> SampledDurationStats:
    """Time until an issue receives its first response (sampled).

    Definition:
        Considers only sampled issues (those whose number appears in ``responses``)
        created inside ``[since, until]`` and not opened by a bot account (author
        ``None`` = deleted account is kept). The response time is from ``created_at`` to
        the first comment by someone other than the issue author or a bot. An issue
        without such a comment is ``pending`` while it is still open; if it was closed
        without a reply it will never get one, so it is counted as ``unanswered_closed``
        (informational) and excluded from ``count`` and ``pending``.

    Formula:
        ``S = {issue in sample : not author.is_bot, since <= created_at <= until}``
        ``d_i = first_response_at_i - created_at_i`` (hours) for issues in ``S`` with a reply
        ``median = P50(d)``, ``p90 = P90(d)``, ``count = |d|``
        ``pending = |{issue in S : no reply, state == "open"}|``
        ``unanswered_closed = |{issue in S : no reply, state == "closed"}|``
        ``sample_size = |S| = count + pending + unanswered_closed``
    """
    first_response = {r.number: r.first_response_at for r in responses}
    hours: list[float] = []
    pending = unanswered_closed = 0
    for issue in issues:
        if issue.number not in first_response or is_bot_user(issue.author):
            continue
        if not in_window(issue.created_at, since, until):
            continue
        responded_at = first_response[issue.number]
        if responded_at is not None:
            hours.append(hours_between(issue.created_at, responded_at))
        elif issue.state == "open":
            pending += 1
        else:
            unanswered_closed += 1
    stats = summarize_durations(hours, pending=pending)
    return SampledDurationStats(
        **stats.model_dump(),
        sample_size=len(hours) + pending + unanswered_closed,
        unanswered_closed=unanswered_closed,
    )


def issue_ratio(issues: Iterable[Issue], since: datetime, until: datetime) -> IssueRatio:
    """Issues opened vs. closed during the window.

    Definition:
        Only issues not opened by a bot account count (author ``None`` = deleted account
        is kept), as in :func:`issue_first_response`. ``opened``: issues created in
        ``[since, until]``. ``closed``: issues whose ``closed_at`` is in the window (they
        may have been opened earlier). ``still_open``: issues opened in the window that
        are still open. ``close_rate`` above 1 means the backlog is shrinking.

    Formula:
        ``H = {issue : not author.is_bot}``
        ``opened = |{issue in H : since <= created_at <= until}|``
        ``closed = |{issue in H : since <= closed_at <= until}|``
        ``still_open = |{issue in H : since <= created_at <= until, state == "open"}|``
        ``close_rate = closed / opened`` (``None`` when ``opened == 0``)
    """
    opened = closed = still_open = 0
    for issue in issues:
        if is_bot_user(issue.author):
            continue
        if in_window(issue.created_at, since, until):
            opened += 1
            if issue.state == "open":
                still_open += 1
        if in_window(issue.closed_at, since, until):
            closed += 1
    close_rate = closed / opened if opened else None
    return IssueRatio(opened=opened, closed=closed, still_open=still_open, close_rate=close_rate)
