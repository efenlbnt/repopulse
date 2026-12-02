# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.0] - 2026-12-03

### Added
- `analyze` and `compare` accept GitHub links as well as `owner/repo`: `https://github.com/owner/repo`, with or without `www.`/scheme, a trailing `/` or `.git`, sub-pages such as `/tree/...` or `/pull/...`, and SSH remotes like `git@github.com:owner/repo.git`. Links to other hosts and to a bare user or organization page (`github.com/owner`) are rejected with a clear message.

## [1.0.1] - 2026-12-02

### Fixed
- The Docker image on GHCR is now published for `linux/arm64` as well as `linux/amd64`, so `docker run ghcr.io/efenlbnt/repopulse` works on Apple Silicon without `--platform`.

## [1.0.0] - 2026-12-02

First public release, published on PyPI as `gh-repopulse` (the command is `repopulse`).

### Added

- CLI: `repopulse analyze owner/repo` with `--since` (`90d`, `12w` or a date), table / JSON / HTML output, `--output`, `--sample-size`, `--no-cache` and `--no-ai`; `repopulse compare` for two repositories side by side; `repopulse cache path` / `cache clear`.
- Metrics engine of pure functions: commit activity, active and new contributors, bus factor, PR merge time, PR review wait, issue first response time, issue close rate and release cadence.
- 0–100 health score with an A–F grade from eight weighted components; weights configurable via `REPOPULSE_HEALTH_WEIGHTS__*`.
- Async GitHub client (httpx) with pagination, concurrent requests and rate-limit handling.
- SQLite response cache with ETag-based conditional requests.
- Versioned JSON output (`AnalysisReport`, `schema_version: 1`) with a published JSON Schema.
- Single-file, offline HTML report with Plotly charts, a light/dark theme toggle and a mobile layout.
- Optional AI health summary written by Claude when `ANTHROPIC_API_KEY` is set (terminal panel, HTML card, `ai_summary` in JSON).
- FastAPI service (`[api]` extra): `/repos/{owner}/{repo}/metrics`, `/report`, `/jobs/{id}` and `/health`, background jobs, per-IP and global rate limits, OpenAPI docs.
- Docker image (non-root, healthcheck) and Docker Compose setup; images published to GHCR.
- PyPI release workflow: `v*` tag → TestPyPI → PyPI (trusted publishing) → GitHub Release.

[1.1.0]: https://github.com/efenlbnt/repopulse/releases/tag/v1.1.0
[1.0.1]: https://github.com/efenlbnt/repopulse/releases/tag/v1.0.1
[1.0.0]: https://github.com/efenlbnt/repopulse/releases/tag/v1.0.0
