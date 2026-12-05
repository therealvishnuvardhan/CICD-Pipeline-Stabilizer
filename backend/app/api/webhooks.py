"""GitHub webhook receiver.

Verifies the signature, stores the delivery (idempotent on the delivery id), queues it for a
worker and answers immediately: GitHub gives up on deliveries that take longer than ~10 s.
"""

import json
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import WebhookDelivery
from app.db.session import get_db
from app.log import get_logger
from app.providers.github.webhook import verify_signature

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
log = get_logger(__name__)

# Events we keep. Everything else is acknowledged and dropped.
HANDLED_EVENTS = {
    "workflow_run",
    "workflow_job",
    "check_suite",
    "check_run",
    "pull_request",
    "installation",
    "installation_repositories",
}

Enqueuer = Callable[[str], None]


def get_enqueuer() -> Enqueuer:
    """Dependency returning a function that queues a delivery for the workers (overridable in tests)."""
    from workers.tasks import process_webhook_delivery

    def enqueue(delivery_pk: str) -> None:
        process_webhook_delivery.delay(delivery_pk)

    return enqueue


@router.post("/github", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(
    request: Request,
    x_github_event: Annotated[str, Header()],
    x_github_delivery: Annotated[str, Header()],
    db: Annotated[Session, Depends(get_db)],
    enqueue: Annotated[Enqueuer, Depends(get_enqueuer)],
    x_hub_signature_256: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    secret = get_settings().github_webhook_secret
    if secret is None:
        # Refuse rather than accept unauthenticated payloads.
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "GITHUB_WEBHOOK_SECRET is not configured")

    body = await request.body()
    if not verify_signature(secret.get_secret_value(), body, x_hub_signature_256):
        log.warning("webhook.bad_signature", delivery=x_github_delivery, gh_event=x_github_event)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid signature")

    if x_github_event == "ping":
        return {"status": "pong"}
    if x_github_event not in HANDLED_EVENTS:
        return {"status": "ignored", "event": x_github_event}

    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Body is not valid JSON") from exc

    existing = db.scalar(select(WebhookDelivery).where(WebhookDelivery.delivery_id == x_github_delivery))
    if existing is not None:
        return {"status": "duplicate", "delivery": x_github_delivery}

    delivery = WebhookDelivery(
        provider="github",
        delivery_id=x_github_delivery,
        event=x_github_event,
        action=payload.get("action"),
        payload=payload,
    )
    db.add(delivery)
    db.commit()

    enqueue(str(delivery.id))
    log.info("webhook.queued", delivery=x_github_delivery, gh_event=x_github_event, action=delivery.action)
    return {"status": "queued", "delivery": x_github_delivery}
