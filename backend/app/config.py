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

    # Learning (Phase 5): similar-incident search and few-shot examples from accepted fixes
    embedding_provider: Literal["auto", "gemini", "local"] = "auto"  # auto: gemini when a key is set
    gemini_embedding_model: str = "gemini-embedding-001"
    memory_min_similarity: float = 0.75  # past fixes below this similarity are not shown to the agent
    memory_examples: int = 2  # accepted fixes added to the prompt as examples
    flaky_window_days: int = 30

    # Agent
    auto_analyze: bool = True  # analyse new incidents automatically when an LLM key is configured
    agent_max_tool_calls: int = 8
    agent_max_patch_attempts: int = 3
    patch_max_files: int = 5
    patch_max_changed_lines: int = 200

    # Patch validation (Phase 4): "sandbox" re-runs the failing step in Docker, "ci" uses a temporary
    # branch and the real CI, "off" only checks that the patch applies.
    validation_mode: Literal["sandbox", "ci", "off"] = "sandbox"
    sandbox_timeout_seconds: int = 600
    sandbox_memory: str = "2g"
    sandbox_cpus: float = 2.0
    sandbox_network: bool = True  # installing dependencies needs it
    sandbox_cache: bool = True  # share pip/npm caches between sandbox runs (named Docker volumes)
    sandbox_max_repo_mb: int = 200
    ci_validation_timeout_seconds: int = 1200
    ci_validation_start_timeout_seconds: int = 180
    ci_validation_poll_seconds: float = 20

    # Reliability
    llm_max_retries: int = 4  # retries on Gemini 429 / 5xx, with back-off
    github_max_retries: int = 3  # retries on GitHub 5xx, rate limits and network errors
    analysis_time_limit_seconds: int = 1800  # an analysis (incl. sandbox runs) is stopped after this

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
