"""Test fixtures: an in-memory SQLite database and a fake job queue, so tests need no Docker."""

from collections.abc import Iterator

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
def _settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", WEBHOOK_SECRET)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def session_factory() -> sessionmaker[Session]:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def queued() -> list[str]:
    return []


@pytest.fixture
def client(session_factory: sessionmaker[Session], queued: list[str]) -> TestClient:
    from app.api.webhooks import get_enqueuer
    from app.db.session import get_db
    from app.main import create_app

    app = create_app()

    def _db() -> Iterator[Session]:
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_enqueuer] = lambda: queued.append
    return TestClient(app)
