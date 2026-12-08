"""Test fixtures: in-memory SQLite, a fake job queue and a temp data dir, so tests need no Docker."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.db import models  # noqa: F401
from app.db.base import Base

WEBHOOK_SECRET = "test-webhook-secret"


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    from app.config import Settings

    # Never read the developer's real .env in tests: it holds real keys and turns on sign-in.
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("GITHUB_TOKEN", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("VALIDATION_MODE", "off")  # tests that validate pass their own fake sandbox
    monkeypatch.setenv("GITHUB_MAX_RETRIES", "0")
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")  # never call an embedding API in tests
    monkeypatch.setenv(
        "LANGSMITH_TRACING", "false"
    )  # tests never send traces  # tests use SQLite and an in-memory agent checkpointer
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def events(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    """Capture live events instead of publishing them to Redis."""
    captured: list[tuple[str, dict[str, Any]]] = []

    def fake_publish(event_type: str, **data: Any) -> None:
        captured.append((event_type, data))

    import app.events

    monkeypatch.setattr(app.events, "publish", fake_publish)
    for module in ("app.services.ingest", "app.services.analysis", "app.services.pr_status", "app.api.reviews"):
        try:
            mod = __import__(module, fromlist=["publish"])
        except ImportError:
            continue
        if hasattr(mod, "publish"):
            monkeypatch.setattr(mod, "publish", fake_publish)
    return captured


@pytest.fixture
def session_factory() -> sessionmaker[Session]:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as s:
        yield s


@pytest.fixture
def queued() -> list[str]:
    return []


@pytest.fixture
def queued_runs() -> list[tuple[Any, ...]]:
    return []


@pytest.fixture
def client(session_factory: sessionmaker[Session], queued: list[str], queued_runs: list[tuple[Any, ...]]) -> TestClient:
    from app.api.repos import get_run_enqueuer
    from app.api.webhooks import get_enqueuer
    from app.db.session import get_db
    from app.main import create_app

    app = create_app()

    def _db() -> Iterator[Session]:
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_enqueuer] = lambda: queued.append
    app.dependency_overrides[get_run_enqueuer] = lambda: lambda *args: queued_runs.append(args)
    return TestClient(app)
