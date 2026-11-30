# RepoPulse

**Measure the pulse of any GitHub repository: activity metrics, health reports and AI summaries, from your terminal or over HTTP.**

[![CI](https://github.com/efenlbnt/repopulse/actions/workflows/ci.yml/badge.svg)](https://github.com/efenlbnt/repopulse/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![mypy: strict](https://img.shields.io/badge/mypy-strict-blue.svg)](https://mypy.readthedocs.io/en/stable/command_line.html#cmdoption-mypy-strict)

> **Status: early development 🚧**
> The project skeleton, configuration and CI are in place. The `analyze` command exists
> but does not fetch or compute anything yet. Everything under "Planned features" is
> not implemented.

## Planned features

- **GitHub data collection**: commits, pull requests, issues and contributors via the GitHub REST API (async).
- **Health metrics**: commit frequency, PR merge time, time to first issue response, bus factor.
- **Terminal report**: Rich tables in the CLI (`repopulse analyze owner/repo`).
- **Interactive HTML report**: single-file report with Plotly charts.
- **AI summary (optional)**: a readable repository health summary written by Claude; skipped when no API key is set.
- **Local cache**: SQLite cache with ETag / conditional requests to save rate limit.
- **Web API**: FastAPI service exposing the same analysis.

## Quickstart

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+.

```bash
git clone https://github.com/efenlbnt/repopulse.git
cd repopulse
uv sync
uv run repopulse --help
uv run repopulse --version
```

`pip install repopulse` from PyPI: **coming soon**.

## Configuration

Settings are read from environment variables or a local `.env` file (see [`.env.example`](.env.example)). Secrets are never stored in the repo.

```bash
cp .env.example .env
```

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `GITHUB_TOKEN` | No (recommended) | — | GitHub token; raises the API rate limit from 60 to 5000 requests/hour. |
| `ANTHROPIC_API_KEY` | No | — | Enables the AI summary. Without it, the tool works fully and the summary is skipped. |
| `REPOPULSE_AI_MODEL` | No | `claude-sonnet-5-5` | Claude model used for the summary. |
| `REPOPULSE_CACHE_PATH` | No | `~/.cache/repopulse/cache.sqlite3` | Location of the SQLite cache. |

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
| [Pydantic v2](https://docs.pydantic.dev/) + pydantic-settings | Validated models and settings loaded from the environment. |
| [pytest](https://docs.pytest.org/) + pytest-socket | Tests run fully offline; any real network call fails the test. |
| [Ruff](https://docs.astral.sh/ruff/) + [mypy --strict](https://mypy.readthedocs.io/) | One fast linter/formatter and full static typing. |
| GitHub Actions | CI on pushes to `main` and on pull requests. |

Planned additions: httpx (async GitHub client), SQLite cache, Jinja2 + Plotly (HTML report), Anthropic SDK (AI summary), FastAPI + Uvicorn (web API), Docker.

## Roadmap

- [x] 01. Project skeleton and CI
- [x] 02. GitHub API client and cache
- [ ] 03. Metrics engine
- [ ] 04. CLI experience
- [ ] 05. Interactive HTML report
- [ ] 06. AI-powered summary
- [ ] 07. FastAPI service
- [ ] 08. Docker and live demo
- [ ] 09. Tests, README and PyPI release

## License

[MIT](LICENSE) © 2026 efenlbnt
