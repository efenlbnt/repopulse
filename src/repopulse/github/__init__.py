"""Async GitHub REST API client with pagination, rate limiting and response caching."""

from repopulse.github.client import GitHubClient, RateLimitStatus
from repopulse.github.errors import AuthenticationError, GitHubError, RateLimited, RepoNotFound

__all__ = [
    "AuthenticationError",
    "GitHubClient",
    "GitHubError",
    "RateLimitStatus",
    "RateLimited",
    "RepoNotFound",
]
