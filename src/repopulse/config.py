"""Application settings loaded from environment variables and an optional ``.env`` file."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from repopulse.metrics import HealthWeights


class Settings(BaseSettings):
    """Runtime configuration for RepoPulse.

    Secrets are only ever read from the environment (or ``.env``); never hard-code them.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="REPOPULSE_",
        env_nested_delimiter="__",
        env_ignore_empty=True,
        extra="ignore",
        populate_by_name=True,
    )

    github_token: SecretStr | None = Field(default=None, validation_alias="GITHUB_TOKEN")
    anthropic_api_key: SecretStr | None = Field(
        default=None,
        validation_alias="ANTHROPIC_API_KEY",
    )
    ai_model: str = "claude-opus-5-5"
    ai_max_tokens: int = Field(default=16000, ge=1)
    """Upper bound for the summary response; the model's thinking counts towards it too."""
    ai_timeout_seconds: float = Field(default=120, gt=0)
    """Per-attempt timeout of the Anthropic API request (the SDK retries once)."""
    cache_path: Path = Path.home() / ".cache" / "repopulse" / "cache.sqlite3"
    cache_ttl_seconds: int = Field(default=3600, ge=0)
    default_since_days: int = Field(default=90, ge=1)
    max_concurrency: int = Field(default=8, ge=1)
    response_sample_size: int = Field(default=100, ge=0)
    github_api_url: str = "https://api.github.com"
    health_weights: HealthWeights = HealthWeights()
    """Override single weights with e.g. ``REPOPULSE_HEALTH_WEIGHTS__ACTIVITY=30``."""
    api_result_ttl_seconds: int = Field(default=3600, ge=1)
    """How long the HTTP API keeps finished analyses (and failed jobs) in memory."""
    api_max_concurrent_analyses: int = Field(default=2, ge=1)
    """Analyses the HTTP API runs at once; further jobs wait as ``pending``."""
    api_requests_per_minute: int = Field(default=60, ge=1)
    """Per-client limit for ``/repos/...`` and ``/jobs/...`` requests."""
    api_analyses_per_hour: int = Field(default=10, ge=1)
    """Per-client limit for requests that start a new analysis (cached results are free)."""
    api_global_analyses_per_hour: int = Field(default=30, ge=1)
    """Server-wide limit for new analyses, protecting the server's GitHub token quota."""
    api_trust_proxy: bool = False
    """Take the client IP from ``X-Forwarded-For``; enable only behind a trusted proxy."""

    @field_validator("cache_path")
    @classmethod
    def _expand_user(cls, value: Path) -> Path:
        """Expand a leading ``~`` so ``.env`` values like ``~/.cache/...`` work."""
        return value.expanduser()

    @property
    def ai_enabled(self) -> bool:
        """AI summaries are optional and only enabled when an API key is configured."""
        return self.anthropic_api_key is not None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings instance (cached)."""
    return Settings()
