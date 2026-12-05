"""Background tasks.

Phase 0: record and log incoming webhook deliveries, and recognise CI failures.
Phase 1 turns failures into pipeline runs, failure events and incidents.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from app.db.models import WebhookDelivery
from app.db.session import get_sessionmaker
from app.log import get_logger
from workers.celery_app import celery_app

log = get_logger(__name__)


def summarize_workflow_failure(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Return the key facts of a failed `workflow_run`, or None if this event is not a failure."""
    run = payload.get("workflow_run") or {}
    if payload.get("action") != "completed" or run.get("conclusion") not in {"failure", "timed_out"}:
        return None
    return {
        "repo": (payload.get("repository") or {}).get("full_name"),
        "run_id": run.get("id"),
        "run_attempt": run.get("run_attempt"),
        "workflow": run.get("name"),
        "branch": run.get("head_branch"),
        "commit_sha": run.get("head_sha"),
        "conclusion": run.get("conclusion"),
        "url": run.get("html_url"),
    }


@celery_app.task(name="webhooks.process_delivery", bind=True, max_retries=3, default_retry_delay=10)
def process_webhook_delivery(self: Any, delivery_pk: str) -> dict[str, Any] | None:
    session = get_sessionmaker()()
    try:
        delivery = session.get(WebhookDelivery, uuid.UUID(delivery_pk))
        if delivery is None:
            log.warning("webhook.delivery_missing", delivery_pk=delivery_pk)
            return None

        failure = None
        if delivery.event == "workflow_run":
            failure = summarize_workflow_failure(delivery.payload)
            if failure:
                log.info("pipeline.failure_detected", **failure)
            else:
                log.info(
                    "workflow_run.ignored",
                    action=delivery.action,
                    conclusion=(delivery.payload.get("workflow_run") or {}).get("conclusion"),
                )
        else:
            log.info("webhook.received", gh_event=delivery.event, action=delivery.action)

        delivery.processed_at = datetime.now(UTC)
        session.commit()
        return failure
    except Exception as exc:
        session.rollback()
        log.exception("webhook.processing_failed", delivery_pk=delivery_pk)
        raise self.retry(exc=exc) from exc
    finally:
        session.close()


@celery_app.task(name="system.ping")
def ping() -> str:
    return "pong"
