import pytest

from app.core import config
from app.core.config import ConfigError, Settings
from tests.conftest import make_settings


def test_secrets_are_hidden_when_printed():
    settings = make_settings(anthropic_api_key="sk-ant-xyz")
    for text in (str(settings), repr(settings), settings.model_dump_json()):
        assert "s" * 40 not in text
        assert "sk-ant-xyz" not in text
        assert "127.0.0.1:1" not in text


def test_defaults():
    settings = Settings(
        assistant_shared_secret="x" * 32,
        assistant_database_url="postgresql+psycopg://a@b/c",
        _env_file=None,
    )
    assert settings.horilla_base_url == "http://web:8000"
    assert settings.claude_model == "claude-sonnet-5-5"
    assert settings.db_pool_size == 5


def test_missing_configuration_gives_a_clear_error(monkeypatch):
    for name in ("ASSISTANT_SHARED_SECRET", "ASSISTANT_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        config.Settings, "model_config", {**config.Settings.model_config, "env_file": None}
    )
    config.get_settings.cache_clear()
    with pytest.raises(ConfigError) as err:
        config.get_settings()
    message = str(err.value)
    assert "ASSISTANT_SHARED_SECRET" in message and "ASSISTANT_DATABASE_URL" in message
    config.get_settings.cache_clear()


def test_short_shared_secret_is_rejected():
    with pytest.raises(ValueError):
        make_settings(assistant_shared_secret="too-short")
