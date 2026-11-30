"""Shared, immutable data contracts between the GitHub client, cache, metrics and reports.

Every model is a frozen Pydantic v2 model holding a *simplified* view of a GitHub REST API
object: only the raw fields needed for metric calculations. Derived values (merge time,
first response time, ...) are computed in ``repopulse.metrics``, never stored here.

Conversion contract
-------------------
Each GitHub-backed model exposes ``from_api(data: dict[str, Any]) -> Self`` which takes one
decoded JSON object exactly as returned by the REST API (e.g. one element of
``GET /repos/{owner}/{repo}/commits``) and flattens nested fields. Unknown keys are ignored;
missing required keys raise ``KeyError`` and malformed values raise
``pydantic.ValidationError``.

All datetimes are timezone-aware and normalised to UTC.
"""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]
"""A timezone-aware datetime, normalised to UTC. Naive datetimes are rejected."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class User(_Frozen):
    """A GitHub account (``simple-user`` in the API schema)."""

    login: str
    type: str
    """GitHub account type: ``"User"``, ``"Bot"`` or ``"Organization"``."""

    @property
    def is_bot(self) -> bool:
        """True for bot accounts (``type == "Bot"`` or a ``[bot]`` login suffix)."""
        return self.type == "Bot" or self.login.endswith("[bot]")

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Self:
        return cls(login=data["login"], type=data["type"])

    @classmethod
    def from_api_optional(cls, data: dict[str, Any] | None) -> Self | None:
        """Convert a nullable user field (deleted accounts / unlinked commit authors)."""
        return None if data is None else cls.from_api(data)


class Repo(_Frozen):
    """Repository metadata from ``GET /repos/{owner}/{repo}``."""

    full_name: str
    description: str | None
    default_branch: str
    stargazers_count: int
    forks_count: int
    open_issues_count: int
    """As reported by GitHub: includes open pull requests."""
    created_at: UtcDatetime
    pushed_at: UtcDatetime | None
    archived: bool
    language: str | None
    license_spdx_id: str | None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Self:
        license_ = data.get("license")
        return cls(
            full_name=data["full_name"],
            description=data.get("description"),
            default_branch=data["default_branch"],
            stargazers_count=data["stargazers_count"],
            forks_count=data["forks_count"],
            open_issues_count=data["open_issues_count"],
            created_at=data["created_at"],
            pushed_at=data.get("pushed_at"),
            archived=data["archived"],
            language=data.get("language"),
            license_spdx_id=license_.get("spdx_id") if license_ else None,
        )


class Commit(_Frozen):
    """One element of ``GET /repos/{owner}/{repo}/commits``."""

    sha: str
    author: User | None
    """Linked GitHub account; ``None`` when the commit email is not tied to an account."""
    author_name: str
    author_email: str
    authored_at: UtcDatetime
    committed_at: UtcDatetime
    message: str
    """First line of the commit message only."""

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Self:
        git = data["commit"]
        message: str = git["message"]
        return cls(
            sha=data["sha"],
            author=User.from_api_optional(data.get("author")),
            author_name=git["author"]["name"],
            author_email=git["author"]["email"],
            authored_at=git["author"]["date"],
            committed_at=git["committer"]["date"],
            message=message.split("\n", 1)[0].strip(),
        )


class PullRequest(_Frozen):
    """One element of ``GET /repos/{owner}/{repo}/pulls?state=all``."""

    number: int
    title: str
    author: User | None
    state: Literal["open", "closed"]
    draft: bool
    created_at: UtcDatetime
    closed_at: UtcDatetime | None
    merged_at: UtcDatetime | None

    @property
    def is_merged(self) -> bool:
        return self.merged_at is not None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Self:
        return cls(
            number=data["number"],
            title=data["title"],
            author=User.from_api_optional(data.get("user")),
            state=data["state"],
            draft=data.get("draft", False),
            created_at=data["created_at"],
            closed_at=data.get("closed_at"),
            merged_at=data.get("merged_at"),
        )


class Issue(_Frozen):
    """One element of ``GET /repos/{owner}/{repo}/issues?state=all`` (pull requests excluded).

    The issues endpoint also returns pull requests (they carry a ``pull_request`` key).
    Callers must filter them out with :meth:`is_pull_request` before calling
    :meth:`from_api`, which rejects them.
    """

    number: int
    title: str
    author: User | None
    state: Literal["open", "closed"]
    created_at: UtcDatetime
    closed_at: UtcDatetime | None
    comments: int
    labels: tuple[str, ...]

    @staticmethod
    def is_pull_request(data: dict[str, Any]) -> bool:
        """Return True if a raw issues-endpoint item is actually a pull request."""
        return "pull_request" in data

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Self:
        if cls.is_pull_request(data):
            msg = f"item #{data.get('number')} is a pull request, not an issue"
            raise ValueError(msg)
        return cls(
            number=data["number"],
            title=data["title"],
            author=User.from_api_optional(data.get("user")),
            state=data["state"],
            created_at=data["created_at"],
            closed_at=data.get("closed_at"),
            comments=data["comments"],
            labels=tuple(label["name"] for label in data.get("labels", [])),
        )


class Contributor(_Frozen):
    """One element of ``GET /repos/{owner}/{repo}/contributors`` (without ``anon=1``)."""

    login: str
    type: str
    contributions: int

    @property
    def is_bot(self) -> bool:
        return User(login=self.login, type=self.type).is_bot

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Self:
        return cls(login=data["login"], type=data["type"], contributions=data["contributions"])


class Release(_Frozen):
    """One element of ``GET /repos/{owner}/{repo}/releases``."""

    tag_name: str
    name: str | None
    published_at: UtcDatetime | None
    """``None`` for draft releases."""
    prerelease: bool
    draft: bool

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Self:
        return cls(
            tag_name=data["tag_name"],
            name=data.get("name") or None,
            published_at=data.get("published_at"),
            prerelease=data["prerelease"],
            draft=data["draft"],
        )


class PullRequestResponse(_Frozen):
    """First-review timing for one sampled pull request.

    Built by the client from ``GET /repos/{owner}/{repo}/pulls/{number}/reviews``.
    ``first_review_at`` is the earliest ``submitted_at`` of a review whose author is neither
    the PR author nor a bot; ``None`` means no such review yet.
    """

    number: int
    first_review_at: UtcDatetime | None


class IssueResponse(_Frozen):
    """First-response timing for one sampled issue.

    Built by the client from ``GET /repos/{owner}/{repo}/issues/{number}/comments``.
    ``first_response_at`` is the earliest ``created_at`` of a comment whose author is
    neither the issue author nor a bot; ``None`` means no such comment yet.
    """

    number: int
    first_response_at: UtcDatetime | None


class RepoSnapshot(_Frozen):
    """Everything fetched for one analysis run: the single input to the metrics engine.

    ``since`` is the start of the analysis window; time-filterable collections (commits,
    pull requests, issues) are expected to cover at least ``[since, fetched_at]``.
    Contributors and releases are not time-filtered by the API.
    """

    repo: Repo
    since: UtcDatetime
    fetched_at: UtcDatetime
    commits: tuple[Commit, ...] = ()
    pull_requests: tuple[PullRequest, ...] = ()
    issues: tuple[Issue, ...] = ()
    contributors: tuple[Contributor, ...] = ()
    releases: tuple[Release, ...] = ()
    pr_responses: tuple[PullRequestResponse, ...] = ()
    """Review timing for a *sample* (the most recent N) of ``pull_requests``.

    A PR is sampled iff its number appears here; unsampled PRs carry no review data.
    """
    issue_responses: tuple[IssueResponse, ...] = ()
    """First-response timing for a *sample* (the most recent N) of ``issues``."""
    response_sample_size: int = 0
    """The N used for both samples above (0 = sampling disabled / not fetched)."""
