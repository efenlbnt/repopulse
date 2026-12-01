"""Progress reporting contract between the GitHub client and the front ends.

The client emits :class:`ProgressEvent` objects while it fetches a snapshot; front ends
(Rich progress bars in the CLI, nothing in the API) subscribe with a
:data:`ProgressCallback`. Events are purely informational: a callback must not raise and
must be cheap, because it runs inline on the event loop.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

Stage = Literal[
    "repo",
    "commits",
    "pull_requests",
    "issues",
    "contributors",
    "releases",
    "reviews",
    "comments",
]
"""Fetch stages, in the order a snapshot is assembled (list stages run concurrently)."""

STAGES: tuple[Stage, ...] = (
    "repo",
    "commits",
    "pull_requests",
    "issues",
    "contributors",
    "releases",
    "reviews",
    "comments",
)


@dataclass(frozen=True, slots=True)
class ProgressEvent:
    """One progress update for a fetch stage.

    ``count`` is cumulative within the stage: items fetched so far for list stages, or
    sampled items processed so far for ``reviews`` / ``comments``. ``total`` is known only
    for the sampling stages (the sample size) and ``repo`` (1); it is ``None`` for paginated
    lists whose length is unknown up front. ``done`` is true exactly once per stage, on its
    final event (a stage that is skipped, e.g. sampling disabled, still emits one
    ``done=True`` event with ``count=0``).
    """

    stage: Stage
    count: int
    done: bool = False
    total: int | None = None


ProgressCallback = Callable[[ProgressEvent], None]
