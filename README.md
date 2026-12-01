# RepoPulse

**Measure the pulse of any GitHub repository: activity metrics and a 0–100 health score in your terminal or as a single-file HTML report, with an optional AI summary written by Claude.**

[![CI](https://github.com/efenlbnt/repopulse/actions/workflows/ci.yml/badge.svg)](https://github.com/efenlbnt/repopulse/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![mypy: strict](https://img.shields.io/badge/mypy-strict-blue.svg)](https://mypy.readthedocs.io/en/stable/command_line.html#cmdoption-mypy-strict)

```bash
uv run repopulse analyze fastapi/fastapi
```

![RepoPulse analyze output for fastapi/fastapi: metric table and health score](docs/media/analyze-fastapi.svg)

> **Status: CLI usable.**
> `analyze`, `compare` and `cache` work end-to-end against the GitHub API;
> `analyze --format html` writes an interactive HTML report;
> with `ANTHROPIC_API_KEY` set, `analyze` adds an AI summary.
> The FastAPI service, Docker image and PyPI
> release are planned (see [Roadmap](#roadmap)).

## Features

**Available now**

- **Repository analysis CLI**: `repopulse analyze owner/repo` prints Rich tables, or JSON with `--format json`.
- **Side-by-side comparison**: `repopulse compare owner/a owner/b`.
- **Interactive HTML report**: `--format html` writes one self-contained file (~1.2 MB) with Plotly charts: weekly commits, contributor share with the bus-factor authors highlighted, PR merge time with median/p90 markers and open issue age. It works offline, has a light/dark theme toggle and adapts to mobile screens.
- **9 metrics**: commit activity, active contributors, new contributors, bus factor, PR merge time, PR review wait, issue first response time, issue close rate, release cadence.
- **0–100 health score with an A–F grade**, built from weighted components; weights are configurable.
- **Async GitHub client** (httpx): pagination, concurrent requests, waits on rate limits.
- **SQLite + ETag cache**: repeat runs revalidate with conditional requests; `304 Not Modified` responses do not count against the rate limit. A second run on `fastapi/fastapi` went from 13.6 s to 0.13 s.
- **Stable JSON contract**: [`docs/schema/analysis-report.schema.json`](docs/schema/analysis-report.schema.json) (`schema_version: 1`).
- **AI summary (optional)**: with `ANTHROPIC_API_KEY` set, `analyze` sends the computed metrics (not raw commits, PRs or issues) to Claude and gets back an overview, strengths, risks and recommendations. It appears as a panel in the terminal, a card in the HTML report and the `ai_summary` field in JSON. The response is validated against a schema (structured outputs) and the prompt is versioned ([`src/repopulse/ai/prompts.py`](src/repopulse/ai/prompts.py), `PROMPT_VERSION`). If the API call fails (error, rate limit, refusal), the analysis still completes and `AI summary skipped: <reason>` is written to stderr.

**Planned**

- FastAPI service exposing the same analysis (step 07).
- Docker image and live demo (step 08).
- PyPI release (step 09).

## Quickstart

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+.

```bash
git clone https://github.com/efenlbnt/repopulse.git
cd repopulse
uv sync
cp .env.example .env              # optional: add GITHUB_TOKEN
uv run repopulse analyze fastapi/fastapi
```

`pip install repopulse` from PyPI: **coming soon**.

## Usage

```bash
# Analyze the last 90 days (default window)
uv run repopulse analyze fastapi/fastapi

# Custom window: days, weeks or a date (UTC midnight)
uv run repopulse analyze fastapi/fastapi --since 12w
uv run repopulse analyze fastapi/fastapi --since 2026-01-01

# JSON output, e.g. piped into jq
uv run repopulse analyze fastapi/fastapi -f json | jq '.health.score'

# Write the report to a file (tables as plain text)
uv run repopulse analyze fastapi/fastapi -o report.txt

# Interactive HTML report (default file: ./fastapi-fastapi-report.html)
uv run repopulse analyze fastapi/fastapi --format html
uv run repopulse analyze fastapi/fastapi --format html -o report.html --open

# Smaller response-time sample, or bypass the cache
uv run repopulse analyze fastapi/fastapi --sample-size 50
uv run repopulse analyze fastapi/fastapi --no-cache

# Skip the AI summary for this run
uv run repopulse analyze fastapi/fastapi --no-ai

# Compare two repositories
uv run repopulse compare fastapi/fastapi pallets/flask --since 30d

# Cache management
uv run repopulse cache path
uv run repopulse cache clear
```

![RepoPulse compare output: two repositories side by side](docs/media/compare.svg)

![RepoPulse HTML report for fastapi/fastapi: health card and charts](docs/media/html-report.png)

Example report generated from fastapi/fastapi: [`docs/example-report.html`](docs/example-report.html). GitHub shows HTML files as source, so download it and open it in a browser.

The AI summary is only written when `ANTHROPIC_API_KEY` is set; without it the summary is skipped silently. `compare` never writes one.

**Privacy and cost:** the AI summary sends the analyzed metrics and public repository details (name, description, stars, license, …) to the Anthropic API; contributor logins and the GitHub token are not sent. Every `analyze` run with a key makes one billable API request (the SDK retries once on transient errors). Turn it off with `--no-ai` or by leaving `ANTHROPIC_API_KEY` empty.

Run `uv run repopulse <command> --help` for all options.

## How the health score works

Each component maps one metric to 0–100 with a piecewise-linear curve; the score is the weighted average, graded `A` (≥85), `B` (≥70), `C` (≥55), `D` (≥40) or `F`.

| Component | Default weight |
|---|---|
| Commit activity | 20 |
| Bus factor | 15 |
| PR merge time | 15 |
| Issue first response | 15 |
| Active contributors | 10 |
| PR review wait | 10 |
| Release cadence | 10 |
| Issue close rate | 5 |

PR review wait and issue first response are measured on a sample of the 100 most recent PRs/issues (bots and draft PRs excluded); without a `GITHUB_TOKEN` the sample is disabled. If a component has nothing to measure in the window, its weight is dropped and the rest are re-normalised. Curves and edge cases are documented in [`src/repopulse/metrics/health.py`](src/repopulse/metrics/health.py).

## Configuration

Settings are read from environment variables or a local `.env` file (see [`.env.example`](.env.example)). Secrets are never stored in the repo.

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `GITHUB_TOKEN` | No (recommended) | — | GitHub token; raises the API rate limit from 60 to 5000 requests/hour and enables the response-time sample. |
| `ANTHROPIC_API_KEY` | No | — | Enables the AI summary. Without it, the tool works fully and the summary is skipped. |
| `REPOPULSE_AI_MODEL` | No | `claude-opus-5-5` | Claude model that writes the AI summary. |
| `REPOPULSE_AI_MAX_TOKENS` | No | `16000` | Response limit for the AI summary (the model's thinking counts towards it). |
| `REPOPULSE_AI_TIMEOUT_SECONDS` | No | `120` | Timeout per Anthropic API attempt. |
| `REPOPULSE_CACHE_PATH` | No | `~/.cache/repopulse/cache.sqlite3` | Location of the SQLite cache. |
| `REPOPULSE_CACHE_TTL_SECONDS` | No | `3600` | Serve cached API responses without revalidation for this long. |
| `REPOPULSE_DEFAULT_SINCE_DAYS` | No | `90` | Default analysis window when `--since` is omitted. |
| `REPOPULSE_MAX_CONCURRENCY` | No | `8` | Maximum parallel GitHub API requests. |
| `REPOPULSE_RESPONSE_SAMPLE_SIZE` | No | `100` | Recent PRs/issues whose reviews/comments are fetched (`0` = off; forced to `0` without `GITHUB_TOKEN`). |
| `REPOPULSE_HEALTH_WEIGHTS__<COMPONENT>` | No | see table above | Relative weight of a health component (`0` drops it). Keys: `ACTIVITY`, `BUS_FACTOR`, `CONTRIBUTORS`, `PR_MERGE_TIME`, `PR_REVIEW_WAIT`, `ISSUE_FIRST_RESPONSE`, `ISSUE_CLOSE_RATE`, `RELEASE_CADENCE`. |

## Development

```bash
uv sync                          # install runtime + dev dependencies
uv run pytest                    # tests with coverage (network access is blocked)
uv run ruff check .              # lint
uv run ruff format --check .     # formatting
uv run mypy                      # strict type-check (src + tests)
uv run pre-commit install        # run the checks on every commit
```

CI runs lint, format check, type-check and tests on Python 3.12 and 3.13, and builds the sdist and wheel.

## Tech stack

| Tool | Why |
|---|---|
| [uv](https://docs.astral.sh/uv/) | Fast, reproducible dependency management with a lockfile. |
| [Typer](https://typer.tiangolo.com/) + [Rich](https://rich.readthedocs.io/) | Type-hint-driven CLI with readable terminal output. |
| [httpx](https://www.python-httpx.org/) (async) | Concurrent GitHub API requests, easy to mock in tests with respx. |
| [Jinja2](https://jinja.palletsprojects.com/) + [Plotly.js](https://plotly.com/javascript/) | HTML report as a single file: an autoescaped template with the plotly.js bundle embedded, so it opens offline. |
| [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python) | Official Claude API client with structured outputs, retries and typed errors for the optional AI summary. |
| SQLite (stdlib) | Zero-dependency local cache for ETag-based conditional requests. |
| [Pydantic v2](https://docs.pydantic.dev/) + pydantic-settings | Validated models and settings loaded from the environment. |
| [pytest](https://docs.pytest.org/) + pytest-socket + respx + syrupy | Tests run fully offline: HTTP is mocked, any real network call fails the test, and JSON / terminal output is pinned with snapshots. |
| [Ruff](https://docs.astral.sh/ruff/) + [mypy --strict](https://mypy.readthedocs.io/) | One fast linter/formatter and full static typing. |
| GitHub Actions | CI on pushes to `main` and on pull requests. |

Planned additions: FastAPI + Uvicorn (web API), Docker.

## Roadmap

- [x] 01. Project skeleton and CI
- [x] 02. GitHub API client and cache
- [x] 03. Metrics engine
- [x] 04. CLI experience
- [x] 05. Interactive HTML report
- [x] 06. AI-powered summary
- [ ] 07. FastAPI service
- [ ] 08. Docker and live demo
- [ ] 09. Tests, README and PyPI release

## License

[MIT](LICENSE) © 2026 efenlbnt

The HTML report embeds the `plotly-basic` build of [plotly.js](https://github.com/plotly/plotly.js), © Plotly Technologies Inc., MIT-licensed ([license](src/repopulse/report/vendor/plotly-LICENSE.txt)).
