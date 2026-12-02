# syntax=docker/dockerfile:1

# --- Build stage: resolve dependencies from uv.lock and install the project into /app/.venv ---
FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

# Dependencies first, so this layer is reused until pyproject.toml or uv.lock change.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-dev --extra api --no-editable

COPY . /app
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra api --no-editable

# --- Runtime stage: the virtualenv only, no uv, no sources ---
FROM python:3.12-slim

LABEL org.opencontainers.image.title="repopulse" \
      org.opencontainers.image.description="Measure the pulse of any GitHub repository: activity metrics and health reports over HTTP." \
      org.opencontainers.image.source="https://github.com/efenlbnt/repopulse" \
      org.opencontainers.image.licenses="MIT"

RUN useradd --system --user-group --uid 10001 --no-create-home repopulse \
    && mkdir /data \
    && chown repopulse:repopulse /data

COPY --from=builder /app/.venv /app/.venv

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    REPOPULSE_CACHE_PATH=/data/cache.sqlite3

VOLUME ["/data"]
USER repopulse
WORKDIR /app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]

# One worker only: jobs and results live in process memory.
CMD ["uvicorn", "repopulse.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
