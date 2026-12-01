"""Compute every metric for a :class:`~repopulse.models.RepoSnapshot`."""

from repopulse.metrics._common import in_window
from repopulse.metrics.activity import weekly_commit_activity
from repopulse.metrics.contributors import active_contributors, bus_factor, new_contributor_ratio
from repopulse.metrics.distributions import (
    commit_author_distribution,
    open_issue_age_histogram,
    pr_merge_time_histogram,
)
from repopulse.metrics.issues import issue_first_response, issue_ratio
from repopulse.metrics.models import Distributions, RepoMetrics
from repopulse.metrics.pulls import pr_merge_time, pr_review_wait
from repopulse.metrics.releases import release_cadence
from repopulse.models import RepoSnapshot


def compute_metrics(snapshot: RepoSnapshot) -> RepoMetrics:
    """Compute all repository metrics over the snapshot's analysis window.

    Definition:
        The window is ``[snapshot.since, snapshot.fetched_at]`` (closed). Every metric is
        computed on that window; the bus factor and the commit author distribution use
        the commits authored inside it.

    Formula:
        ``window_days = (until - since) / 1 day``; the other fields are documented on
        their respective functions.
    """
    since, until = snapshot.since, snapshot.fetched_at
    window_commits = [c for c in snapshot.commits if in_window(c.authored_at, since, until)]
    return RepoMetrics(
        repo=snapshot.repo.full_name,
        since=since,
        until=until,
        window_days=(until - since).total_seconds() / 86400,
        commit_activity=weekly_commit_activity(snapshot.commits, since, until),
        active_contributors=active_contributors(snapshot.commits, since, until),
        bus_factor=bus_factor(window_commits),
        pr_merge_time=pr_merge_time(snapshot.pull_requests, since, until),
        pr_review_wait=pr_review_wait(snapshot.pull_requests, snapshot.pr_responses, since, until),
        issue_first_response=issue_first_response(
            snapshot.issues, snapshot.issue_responses, since, until
        ),
        issue_ratio=issue_ratio(snapshot.issues, since, until),
        release_cadence=release_cadence(snapshot.releases, since, until),
        new_contributors=new_contributor_ratio(
            snapshot.commits, snapshot.contributors, since, until
        ),
        distributions=Distributions(
            pr_merge_time=pr_merge_time_histogram(snapshot.pull_requests, since, until),
            open_issue_age=open_issue_age_histogram(snapshot.issues, since, until),
            commit_authors=commit_author_distribution(window_commits),
        ),
    )
