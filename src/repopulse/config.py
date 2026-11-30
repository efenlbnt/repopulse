"""Application settings loaded from environment variables and an optional ``.env`` file."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for RepoPulse.

    Secrets are only ever read from the environment (or ``.env``); never hard-code them.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="REPOPULSE_",
        env_ignore_empty=True,
        extra="ignore",
        populate_by_name=True,
    )

    github_token: SecretStr | None = Field(default=None, validation_alias="GITHUB_TOKEN")
    anthropic_api_key: SecretStr | None = Field(
        default=None,
        validation_alias="ANTHROPIC_API_KEY",
    )
    ai_model: str = "claude-sonnet-5-5"
    cache_path: Path = Path.home() / ".cache" / "repopulse" / "cache.sqlite3"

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
