import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import WebhookDelivery
from app.providers.github.webhook import compute_signature, verify_signature
from tests.conftest import WEBHOOK_SECRET
from workers import tasks

FAILED_RUN: dict[str, Any] = {
    "action": "completed",
    "repository": {"full_name": "octo/sample-python"},
    "workflow_run": {
        "id": 42,
        "run_attempt": 1,
        "name": "CI",
        "head_branch": "main",
        "head_sha": "abc123",
        "conclusion": "failure",
        "html_url": "https://github.com/octo/sample-python/actions/runs/42",
    },
}


def post(
    client: TestClient,
    payload: dict[str, Any],
    event: str = "workflow_run",
    delivery: str = "d-1",
    secret: str = WEBHOOK_SECRET,
):
    body = json.dumps(payload).encode()
    return client.post(
        "/webhooks/github",
        content=body,
        headers={
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": delivery,
            "X-Hub-Signature-256": compute_signature(secret, body),
            "Content-Type": "application/json",
        },
    )


# --- signature ---------------------------------------------------------------


def test_verify_signature_accepts_valid_and_rejects_others() -> None:
    body = b'{"a":1}'
    assert verify_signature("s", body, compute_signature("s", body))
    assert not verify_signature("s", body, compute_signature("other", body))
    assert not verify_signature("s", body, None)
    assert not verify_signature("s", body, "sha1=abc")


# --- endpoint ----------------------------------------------------------------


def test_valid_failure_is_stored_and_queued(
    client: TestClient, session_factory: sessionmaker[Session], queued: list[str]
) -> None:
    res = post(client, FAILED_RUN)
    assert res.status_code == 202
    assert res.json()["status"] == "queued"
    with session_factory() as s:
        delivery = s.scalar(select(WebhookDelivery))
        assert delivery is not None
        assert delivery.event == "workflow_run" and delivery.action == "completed"
    assert queued == [str(delivery.id)]


def test_bad_signature_is_rejected(client: TestClient, queued: list[str]) -> None:
    res = post(client, FAILED_RUN, secret="wrong")
    assert res.status_code == 401
    assert queued == []


def test_duplicate_delivery_is_not_queued_twice(client: TestClient, queued: list[str]) -> None:
    assert post(client, FAILED_RUN, delivery="same").json()["status"] == "queued"
    assert post(client, FAILED_RUN, delivery="same").json()["status"] == "duplicate"
    assert len(queued) == 1


def test_ping_and_unhandled_events(client: TestClient, queued: list[str]) -> None:
    assert post(client, {"zen": "hi"}, event="ping").json() == {"status": "pong"}
    assert post(client, {}, event="star").json()["status"] == "ignored"
    assert queued == []


def test_missing_secret_refuses_webhooks(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "github_webhook_secret", None)
    assert post(client, FAILED_RUN).status_code == 503


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


# --- worker ------------------------------------------------------------------


def test_summarize_workflow_failure() -> None:
    summary = tasks.summarize_workflow_failure(FAILED_RUN)
    assert summary is not None
    assert summary["repo"] == "octo/sample-python" and summary["run_id"] == 42
    success = {**FAILED_RUN, "workflow_run": {**FAILED_RUN["workflow_run"], "conclusion": "success"}}
    assert tasks.summarize_workflow_failure(success) is None
    assert tasks.summarize_workflow_failure({**FAILED_RUN, "action": "requested"}) is None


def test_worker_processes_delivery(
    client: TestClient, session_factory: sessionmaker[Session], queued: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    post(client, FAILED_RUN)
    monkeypatch.setattr(tasks, "get_sessionmaker", lambda: session_factory)
    dispatched: list[tuple[Any, ...]] = []
    monkeypatch.setattr(tasks.ingest_failed_run, "delay", lambda *args: dispatched.append(args))

    result = tasks.process_webhook_delivery.apply(args=[queued[0]]).get()

    assert result is not None and result["run_id"] == 42
    assert dispatched == [("github", "octo", "sample-python", 42, None)]
    with session_factory() as s:
        delivery = s.scalar(select(WebhookDelivery))
        assert delivery is not None and delivery.processed_at is not None
