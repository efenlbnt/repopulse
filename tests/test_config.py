"""Tests for environment-driven settings."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from repopulse.config import Settings, get_settings
from repopulse.metrics import HealthWeights


def test_defaults_without_environment() -> None:
    settings = Settings()

    assert settings.github_token is None
    assert settings.anthropic_api_key is None
    assert settings.ai_model
    assert settings.cache_path.name == "cache.sqlite3"
    assert settings.ai_enabled is False


def test_secrets_are_read_from_unprefixed_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test_token")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")

    settings = Settings()

    assert settings.github_token is not None
    assert settings.github_token.get_secret_value() == "ghp_test_token"
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-ant-test"


def test_other_settings_use_repopulse_prefix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cache = tmp_path / "custom.sqlite3"
    monkeypatch.setenv("REPOPULSE_AI_MODEL", "claude-test-model")
    monkeypatch.setenv("REPOPULSE_CACHE_PATH", str(cache))

    settings = Settings()

    assert settings.ai_model == "claude-test-model"
    assert settings.cache_path == cache


def test_secrets_are_masked_in_repr_and_dump(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_super_secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-super-secret")

    settings = Settings()

    for rendered in (repr(settings), str(settings), settings.model_dump_json()):
        assert "ghp_super_secret" not in rendered
        assert "sk-ant-super-secret" not in rendered


def test_ai_enabled_when_api_key_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")

    assert Settings().ai_enabled is True


def test_dotenv_in_working_directory_is_read(tmp_path: Path) -> None:
    # The autouse fixture chdirs into tmp_path, so this is the cwd-relative ``.env``.
    (tmp_path / ".env").write_text("GITHUB_TOKEN=from-dotenv\n", encoding="utf-8")

    settings = Settings()

    assert settings.github_token is not None
    assert settings.github_token.get_secret_value() == "from-dotenv"


def test_get_settings_is_cached() -> None:
    assert get_settings() is get_settings()


def test_cache_path_expands_home_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("REPOPULSE_CACHE_PATH", "~/.cache/repopulse/cache.sqlite3")

    settings = Settings()

    assert settings.cache_path == tmp_path / ".cache" / "repopulse" / "cache.sqlite3"


def test_client_settings_defaults() -> None:
    settings = Settings()

    assert settings.cache_ttl_seconds == 3600
    assert settings.default_since_days == 90
    assert settings.max_concurrency == 8
    assert settings.response_sample_size == 100
    assert settings.github_api_url == "https://api.github.com"


def test_client_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOPULSE_CACHE_TTL_SECONDS", "60")
    monkeypatch.setenv("REPOPULSE_DEFAULT_SINCE_DAYS", "30")
    monkeypatch.setenv("REPOPULSE_MAX_CONCURRENCY", "2")
    monkeypatch.setenv("REPOPULSE_RESPONSE_SAMPLE_SIZE", "0")
    monkeypatch.setenv("REPOPULSE_GITHUB_API_URL", "https://ghe.example.com/api/v3")

    settings = Settings()

    assert settings.cache_ttl_seconds == 60
    assert settings.default_since_days == 30
    assert settings.max_concurrency == 2
    assert settings.response_sample_size == 0
    assert settings.github_api_url == "https://ghe.example.com/api/v3"


def test_empty_values_in_dotenv_are_treated_as_unset(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("GITHUB_TOKEN=\nANTHROPIC_API_KEY=\n", encoding="utf-8")

    settings = Settings()

    assert settings.github_token is None
    assert settings.anthropic_api_key is None
    assert settings.ai_enabled is False


def test_negative_response_sample_size_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOPULSE_RESPONSE_SAMPLE_SIZE", "-1")

    with pytest.raises(ValidationError):
        Settings()


def test_health_weights_default() -> None:
    assert Settings().health_weights == HealthWeights()


def test_health_weights_nested_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPOPULSE_HEALTH_WEIGHTS__ACTIVITY", "30")
    monkeypatch.setenv("REPOPULSE_HEALTH_WEIGHTS__RELEASE_CADENCE", "0")

    weights = Settings().health_weights

    assert weights.activity == 30
    assert weights.release_cadence == 0
    assert weights.bus_factor == HealthWeights().bus_factor  # untouched weights keep defaults


def test_health_weights_from_dotenv(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("REPOPULSE_HEALTH_WEIGHTS__BUS_FACTOR=40\n", encoding="utf-8")

    assert Settings().health_weights.bus_factor == 40


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("REPOPULSE_HEALTH_WEIGHTS__ACTIVITY", "-1"),
        ("REPOPULSE_HEALTH_WEIGHTS__NOT_A_COMPONENT", "5"),
    ],
)
def test_invalid_health_weights_are_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings()


def test_nested_delimiter_keeps_secret_aliases_and_flat_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test_token")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("REPOPULSE_DEFAULT_SINCE_DAYS", "14")
    monkeypatch.setenv("REPOPULSE_HEALTH_WEIGHTS__ACTIVITY", "25")

    settings = Settings()

    assert settings.github_token is not None
    assert settings.github_token.get_secret_value() == "ghp_test_token"
    assert settings.anthropic_api_key is not None
    assert settings.default_since_days == 14
    assert settings.health_weights.activity == 25
