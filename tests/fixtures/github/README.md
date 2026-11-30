# GitHub API fixtures

Shrunk, hand-crafted GitHub REST API responses for a fictional repository **`acme/rocket`**. They follow the real response shape (only the fields our models read, plus a few typical extras like `node_id` / `html_url`). Nothing here was downloaded from GitHub.

Tests use a fixed window: `since = 2026-09-01T00:00:00Z`, `now = 2026-11-30T00:00:00Z`.
Load them with `tests.fixtures.load_github_fixture(name)`. Build `Link` headers with `tests.fixtures.link_header(next_url, last_url)`.

| File | Endpoint | Contents / edge cases | Test scenario |
|---|---|---|---|
| `repo.json` | `GET /repos/{o}/{r}` | MIT license, `open_issues_count=4` (2 issues + 2 PRs) | Repo metadata, `Repo.from_api` |
| `commits_page1.json` | `GET /commits` p1 | 3 commits: multi-line message (alice), `dependabot[bot]` (type `Bot`, committer `web-flow`), `author: null` (authored 11-09, committed 11-10) | `Link` pagination, bot/unlinked authors |
| `commits_page2.json` | `GET /commits` p2 | 2 commits (bob 10-15, carol 09-03), all within the window | Last page (no `rel="next"`) |
| `pulls_page1.json` | `GET /pulls?state=all&sort=updated&direction=desc` p1 | #42 open, #41 merged, #40 draft | Pagination, PR states |
| `pulls_page2.json` | same, p2 | #38 closed without merge (bot), #37 created before `since` but updated after it, #35 `updated_at` 08-15 < `since` | Early stop on `updated_at < since` |
| `issues.json` | `GET /issues?state=all` | 6 items: 4 issues + 2 PRs (#42, #41 have a `pull_request` key); labels; #30 created before `since` | Filtering out PRs, labels, comments |
| `contributors.json` | `GET /contributors` | 5 contributors, `dependabot[bot]` included | Bot detection, bus factor |
| `releases.json` | `GET /releases` | draft (`published_at: null`), prerelease, `name: ""`, v1.1.0 published before `since` | Release filtering |
| `not_found.json` | 404 body | `"Not Found"` | `RepoNotFound` |
| `rate_limited.json` | 403 body | `"API rate limit exceeded ..."` | `RateLimited` (send with `x-ratelimit-remaining: 0`) |
| `empty_repo_409.json` | 409 body | `"Git Repository is empty."` | Empty repo: commits → empty list |
