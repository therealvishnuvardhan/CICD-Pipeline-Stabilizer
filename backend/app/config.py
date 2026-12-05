"""Application settings, loaded from environment variables (and a .env file if present)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_json: bool = False
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    # Infrastructure
    database_url: str = "postgresql+psycopg://stabilizer:stabilizer@localhost:5433/stabilizer"
    redis_url: str = "redis://localhost:6379/0"

    # GitHub
    github_webhook_secret: SecretStr | None = None
    github_app_id: str | None = None
    github_app_private_key_path: str | None = None
    github_token: SecretStr | None = None  # Personal access token mode (quick start)

    # LLM
    llm_provider: Literal["gemini"] = "gemini"
    gemini_api_key: SecretStr | None = None
    # Model ids are config, not code: Google updates model versions and free-tier quotas often.
    gemini_model_fast: str = "gemini-3.5-flash"  # classification, summaries, tool loops
    gemini_model_smart: str = "gemini-3.5-flash"  # patch generation (switch to a Pro model if your plan has it)
    llm_temperature: float = 0.1


@lru_cache
def get_settings() -> Settings:
    return Settings()
