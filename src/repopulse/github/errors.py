"""Exceptions raised by the GitHub client.

Messages are written for end users (the CLI prints them as-is) and never contain the
access token.
"""

from datetime import UTC, datetime


class GitHubError(Exception):
    """Base class for all GitHub API failures.

    ``status_code`` is the HTTP status of the failing response, or ``None`` for
    transport-level errors (DNS, timeouts, ...).
    """

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class RepoNotFound(GitHubError):  # noqa: N818 - name fixed by the step plan
    """The repository does not exist or is not visible with the current credentials (404)."""

    def __init__(self, owner: str, repo: str) -> None:
        super().__init__(
            f"Repository '{owner}/{repo}' was not found. Check the name; for private "
            "repositories set GITHUB_TOKEN to a token with access to it.",
            status_code=404,
        )
        self.owner = owner
        self.repo = repo


class AuthenticationError(GitHubError):
    """GitHub rejected the credentials (401)."""

    def __init__(self) -> None:
        super().__init__(
            "GitHub rejected the access token (401 Bad credentials). Check that "
            "GITHUB_TOKEN is valid and not expired.",
            status_code=401,
        )


class RateLimited(GitHubError):  # noqa: N818 - name fixed by the step plan
    """The rate limit is exhausted and the required wait exceeds the allowed maximum."""

    def __init__(self, reset_at: datetime, *, status_code: int | None = None) -> None:
        super().__init__(
            "GitHub API rate limit exceeded; it resets at "
            f"{reset_at.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC. "
            "Try again later, or set GITHUB_TOKEN to get a higher limit.",
            status_code=status_code,
        )
        self.reset_at = reset_at
