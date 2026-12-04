from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Every setting comes from the environment or the .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    horilla_base_url: str = "http://localhost:8000"
    assistant_shared_secret: SecretStr
    anthropic_api_key: SecretStr | None = None
    claude_model: str = "claude-sonnet-5-5"
    request_timeout_seconds: float = 10


@lru_cache
def get_settings() -> Settings:
    return Settings()
