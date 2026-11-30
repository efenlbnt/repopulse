"""Tests for the shared GitHub data models."""

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from repopulse.models import (
    Commit,
    Contributor,
    Issue,
    PullRequest,
    Release,
    Repo,
    RepoSnapshot,
    User,
)

USER = {"login": "octocat", "id": 1, "type": "User", "site_admin": False}
BOT = {"login": "dependabot[bot]", "id": 2, "type": "Bot"}

REPO: dict[str, Any] = {
    "full_name": "octo/hello",
    "description": "Hello world",
    "default_branch": "main",
    "stargazers_count": 10,
    "forks_count": 2,
    "open_issues_count": 3,
    "created_at": "2020-01-01T00:00:00Z",
    "pushed_at": "2024-05-01T12:00:00Z",
    "archived": False,
    "language": "Python",
    "license": {"key": "mit", "spdx_id": "MIT"},
    "owner": USER,
}

COMMIT: dict[str, Any] = {
    "sha": "abc123",
    "commit": {
        "author": {"name": "Octo Cat", "email": "o@example.com", "date": "2024-05-01T10:00:00Z"},
        "committer": {"name": "GitHub", "email": "n@example.com", "date": "2024-05-01T11:00:00Z"},
        "message": "feat: add thing\n\nLonger body.",
    },
    "author": USER,
    "committer": None,
}

PULL: dict[str, Any] = {
    "number": 7,
    "title": "Add thing",
    "user": USER,
    "state": "closed",
    "draft": False,
    "created_at": "2024-05-01T00:00:00Z",
    "closed_at": "2024-05-02T00:00:00Z",
    "merged_at": "2024-05-02T00:00:00Z",
}

ISSUE: dict[str, Any] = {
    "number": 8,
    "title": "Bug",
    "user": USER,
    "state": "open",
    "created_at": "2024-05-01T00:00:00Z",
    "closed_at": None,
    "comments": 4,
    "labels": [{"id": 1, "name": "bug"}, {"id": 2, "name": "good first issue"}],
}

RELEASE: dict[str, Any] = {
    "tag_name": "v1.0.0",
    "name": "",
    "published_at": "2024-05-03T00:00:00Z",
    "prerelease": False,
    "draft": False,
}


def test_user_bot_detection() -> None:
    assert User.from_api(BOT).is_bot is True
    assert User.from_api(USER).is_bot is False
    assert User(login="renovate[bot]", type="User").is_bot is True
    assert User.from_api_optional(None) is None


def test_repo_from_api_flattens_license_and_parses_utc() -> None:
    repo = Repo.from_api(REPO)

    assert repo.full_name == "octo/hello"
    assert repo.license_spdx_id == "MIT"
    assert repo.created_at == datetime(2020, 1, 1, tzinfo=UTC)
    assert repo.created_at.tzinfo is UTC


def test_repo_without_license_or_push() -> None:
    repo = Repo.from_api({**REPO, "license": None, "pushed_at": None, "description": None})

    assert repo.license_spdx_id is None
    assert repo.pushed_at is None
    assert repo.description is None


def test_commit_from_api_uses_first_message_line() -> None:
    commit = Commit.from_api(COMMIT)

    assert commit.sha == "abc123"
    assert commit.author == User(login="octocat", type="User")
    assert commit.author_name == "Octo Cat"
    assert commit.message == "feat: add thing"
    assert commit.authored_at == datetime(2024, 5, 1, 10, tzinfo=UTC)
    assert commit.committed_at == datetime(2024, 5, 1, 11, tzinfo=UTC)


def test_commit_without_linked_account() -> None:
    assert Commit.from_api({**COMMIT, "author": None}).author is None


def test_offset_datetimes_are_normalised_to_utc() -> None:
    data = {**COMMIT, "commit": {**COMMIT["commit"]}}
    data["commit"]["author"] = {**COMMIT["commit"]["author"], "date": "2024-05-01T13:00:00+03:00"}

    authored = Commit.from_api(data).authored_at

    assert authored == datetime(2024, 5, 1, 10, tzinfo=UTC)
    assert authored.utcoffset() == timedelta(0)


def test_naive_datetime_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Release.from_api({**RELEASE, "published_at": "2024-05-03T00:00:00"})


def test_pull_request_from_api() -> None:
    pr = PullRequest.from_api(PULL)

    assert pr.number == 7
    assert pr.is_merged is True
    assert pr.author is not None
    assert pr.author.login == "octocat"


def test_open_pull_request_with_deleted_author() -> None:
    pr = PullRequest.from_api(
        {**PULL, "state": "open", "user": None, "closed_at": None, "merged_at": None}
    )

    assert pr.author is None
    assert pr.is_merged is False


def test_issue_from_api_collects_label_names() -> None:
    issue = Issue.from_api(ISSUE)

    assert issue.labels == ("bug", "good first issue")
    assert issue.comments == 4
    assert issue.closed_at is None


def test_issue_from_api_rejects_pull_requests() -> None:
    data = {**ISSUE, "pull_request": {"url": "https://api.github.com/repos/octo/hello/pulls/8"}}

    assert Issue.is_pull_request(data) is True
    assert Issue.is_pull_request(ISSUE) is False
    with pytest.raises(ValueError, match="pull request"):
        Issue.from_api(data)


def test_contributor_from_api() -> None:
    human = Contributor.from_api({**USER, "contributions": 42})
    bot = Contributor.from_api({**BOT, "contributions": 5})

    assert human.contributions == 42
    assert human.is_bot is False
    assert bot.is_bot is True


def test_release_empty_name_becomes_none() -> None:
    release = Release.from_api(RELEASE)

    assert release.name is None
    assert release.published_at == datetime(2024, 5, 3, tzinfo=UTC)


def test_models_are_frozen() -> None:
    repo = Repo.from_api(REPO)

    with pytest.raises(ValidationError):
        repo.full_name = "other/repo"  # type: ignore[misc]


def test_missing_required_key_raises_key_error() -> None:
    with pytest.raises(KeyError):
        Repo.from_api({"full_name": "octo/hello"})


def test_snapshot_round_trips_through_json() -> None:
    snapshot = RepoSnapshot(
        repo=Repo.from_api(REPO),
        since=datetime(2024, 2, 1, tzinfo=timezone(timedelta(hours=3))),
        fetched_at=datetime(2024, 5, 4, tzinfo=UTC),
        commits=(Commit.from_api(COMMIT),),
        pull_requests=(PullRequest.from_api(PULL),),
        issues=(Issue.from_api(ISSUE),),
        contributors=(Contributor.from_api({**USER, "contributions": 1}),),
        releases=(Release.from_api(RELEASE),),
    )

    restored = RepoSnapshot.model_validate_json(snapshot.model_dump_json())

    assert restored == snapshot
    assert restored.since.tzinfo is UTC
