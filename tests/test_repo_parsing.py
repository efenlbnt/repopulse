"""Tests for ``parse_repo``: ``owner/repo`` names and GitHub links (plan step 10 tables)."""

import pytest

from repopulse.validation import parse_repo


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # Plain names keep today's behaviour.
        ("pallets/click", "pallets/click"),
        ("octo-org/my.repo_name-2", "octo-org/my.repo_name-2"),
        # Links copied from the browser.
        ("https://github.com/pallets/click", "pallets/click"),
        ("http://github.com/pallets/click", "pallets/click"),
        ("https://www.github.com/pallets/click", "pallets/click"),
        ("github.com/pallets/click", "pallets/click"),
        ("https://GitHub.com/pallets/click", "pallets/click"),
        # Trailing slash, .git, query and fragment are ignored.
        ("https://github.com/pallets/click/", "pallets/click"),
        ("https://github.com/pallets/click.git", "pallets/click"),
        ("https://github.com/pallets/click?tab=readme-ov-file", "pallets/click"),
        ("https://github.com/pallets/click#readme", "pallets/click"),
        # Deeper pages keep only the first two path segments.
        ("https://github.com/fastapi/fastapi/tree/master/docs", "fastapi/fastapi"),
        ("https://github.com/fastapi/fastapi/pull/123", "fastapi/fastapi"),
        ("https://github.com/fastapi/fastapi/issues", "fastapi/fastapi"),
        ("https://github.com/fastapi/fastapi/blob/main/x.py", "fastapi/fastapi"),
        # SSH clone URLs.
        ("git@github.com:pallets/click.git", "pallets/click"),
        ("git@github.com:pallets/click", "pallets/click"),
        ("ssh://git@github.com/pallets/click", "pallets/click"),
        ("ssh://git@github.com/pallets/click.git", "pallets/click"),
        # Surrounding whitespace is trimmed.
        ("  pallets/click  ", "pallets/click"),
        ("\thttps://github.com/pallets/click\n", "pallets/click"),
    ],
)
def test_parse_repo_accepts(value: str, expected: str) -> None:
    assert parse_repo(value) == expected


@pytest.mark.parametrize(
    ("value", "match"),
    [
        # Other hosts (including GitHub's own gist host) mention github.com.
        ("https://gitlab.com/a/b", "github.com"),
        ("gitlab.com/a/b", "github.com"),
        ("https://gist.github.com/pallets/0123456789abcdef", "github.com"),
        # Look-alike hosts must not pass as github.com.
        ("http://github.com.evil.com/pallets/click", "github.com"),
        ("https://github.com@evil.com/pallets/click", "github.com"),
        # A user or organization page is not a repository.
        ("https://github.com/pallets", "repositor"),
        ("https://github.com/pallets/", "repositor"),
        ("https://github.com/", "repo"),
        # Names that are still invalid after normalization get the owner/repo format hint.
        ("https://github.com/a/..", "owner/repo"),
        ("https://github.com/a/.", "owner/repo"),
        ("https://github.com/-owner/repo", "owner/repo"),
        ("https://github.com/own%20er/repo", "owner/repo"),
        ("owner/..", "owner/repo"),
        ("own er/repo", "owner/repo"),
    ],
)
def test_parse_repo_rejects(value: str, match: str) -> None:
    with pytest.raises(ValueError, match=f"(?i){match}"):
        parse_repo(value)
