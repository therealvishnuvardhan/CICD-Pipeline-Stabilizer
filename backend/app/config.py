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

    # Storage for redacted job logs
    data_dir: str = "./data"

    # Triage
    triage_max_excerpt_lines: int = 250

    # Polling fallback for missed webhooks (0 disables)
    poll_interval_seconds: int = 300
    poll_lookback_hours: int = 24

    # GitHub
    github_api_url: str = "https://api.github.com"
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
    gemini_rpm: int = 10  # requests per minute per model, shared by all workers (free-tier safe)
    llm_cache_ttl_seconds: int = 7 * 24 * 3600  # identical structured calls are answered from cache

    # Agent
    auto_analyze: bool = True  # analyse new incidents automatically when an LLM key is configured
    agent_max_tool_calls: int = 8
    agent_max_patch_attempts: int = 3
    patch_max_files: int = 5
    patch_max_changed_lines: int = 200

    # Pull requests
    pr_label: str = "ci-stabilizer"

    # UI sign-in (optional). With no OAuth app configured the UI is open and actions are recorded as
    # `local_actor`; fine on your own machine, not on a shared server.
    frontend_url: str = "http://localhost:3000"
    github_oauth_client_id: str | None = None
    github_oauth_client_secret: SecretStr | None = None
    allowed_github_users: list[str] = Field(default_factory=list)  # required when OAuth is on
    session_secret: SecretStr | None = None
    local_actor: str = "local-user"

    # Notifications (optional): a Slack or Discord incoming-webhook URL
    notify_webhook_url: SecretStr | None = None

    # LangSmith tracing of agent runs (optional). Sends prompts (redacted logs, repo code) to LangSmith.
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "ci-stabilizer"
    langsmith_endpoint: str | None = None  # e.g. https://eu.api.smith.langchain.com for the EU region


@lru_cache
def get_settings() -> Settings:
    return Settings()
