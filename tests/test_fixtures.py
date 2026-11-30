"""Guard tests: every GitHub fixture parses with the matching model's ``from_api``."""

from datetime import UTC, datetime
from typing import Any

import pytest

from repopulse.models import Commit, Contributor, Issue, PullRequest, Release, Repo
from tests.fixtures import link_header, load_github_fixture

SINCE = datetime(2026, 9, 1, tzinfo=UTC)
NOW = datetime(2026, 11, 30, tzinfo=UTC)


def _items(name: str) -> list[dict[str, Any]]:
    data = load_github_fixture(name)
    assert isinstance(data, list)
    return data


def test_repo_fixture_parses() -> None:
    repo = Repo.from_api(load_github_fixture("repo"))
    assert repo.full_name == "acme/rocket"
    assert repo.license_spdx_id == "MIT"


def test_commit_fixtures_parse_with_edge_cases() -> None:
    commits = [Commit.from_api(c) for c in _items("commits_page1") + _items("commits_page2")]
    assert len(commits) == 5
    assert any(c.author is None for c in commits)
    assert any(c.author is not None and c.author.is_bot for c in commits)
    assert any("\n" in c["commit"]["message"] for c in _items("commits_page1"))
    assert all(SINCE <= c.committed_at < NOW for c in commits)
    dates = [c.committed_at for c in commits]
    assert dates == sorted(dates, reverse=True)


def test_pull_fixtures_parse_and_are_sorted_by_updated_desc() -> None:
    raw = _items("pulls_page1") + _items("pulls_page2")
    prs = [PullRequest.from_api(p) for p in raw]
    assert any(p.state == "open" and not p.draft for p in prs)
    assert any(p.draft for p in prs)
    assert any(p.is_merged for p in prs)
    assert any(p.state == "closed" and not p.is_merged for p in prs)
    updated = [datetime.fromisoformat(p["updated_at"]) for p in raw]
    assert updated == sorted(updated, reverse=True)
    # Early-stop trigger: the last item of the last page was updated before ``since``.
    assert updated[-1] < SINCE
    assert all(u >= SINCE for u in updated[:-1])


def test_issue_fixture_contains_prs_that_must_be_filtered() -> None:
    raw = _items("issues")
    real = [i for i in raw if not Issue.is_pull_request(i)]
    assert len(real) < len(raw)
    issues = [Issue.from_api(i) for i in real]
    assert {i.state for i in issues} == {"open", "closed"}
    assert any(i.labels for i in issues)
    assert any(i.created_at < SINCE for i in issues)
    with pytest.raises(ValueError, match="pull request"):
        Issue.from_api(next(i for i in raw if Issue.is_pull_request(i)))


def test_contributor_fixture_includes_bot() -> None:
    contributors = [Contributor.from_api(c) for c in _items("contributors")]
    assert any(c.is_bot for c in contributors)


def test_release_fixture_edge_cases() -> None:
    releases = [Release.from_api(r) for r in _items("releases")]
    assert any(r.draft and r.published_at is None for r in releases)
    assert any(r.prerelease for r in releases)
    assert any(r.published_at is not None and r.published_at < SINCE for r in releases)
    assert any(r.name is None for r in releases)  # empty "name" normalised to None


@pytest.mark.parametrize(
    ("name", "fragment"),
    [
        ("not_found", "Not Found"),
        ("rate_limited", "API rate limit exceeded"),
        ("empty_repo_409", "Git Repository is empty."),
    ],
)
def test_error_fixtures(name: str, fragment: str) -> None:
    body = load_github_fixture(name)
    assert fragment in body["message"]
    assert body["documentation_url"].startswith("https://docs.github.com/")


def test_link_header() -> None:
    nxt = "https://api.github.com/repositories/1/pulls?page=2"
    last = "https://api.github.com/repositories/1/pulls?page=3"
    assert link_header(nxt, last) == f'<{nxt}>; rel="next", <{last}>; rel="last"'
    assert link_header(nxt) == f'<{nxt}>; rel="next"'
    assert link_header(None) == ""
