"""Phase 5 insights: metrics, flaky tests, and similar / recurring incidents."""

import uuid
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Incident, IncidentMemory
from app.db.session import get_db
from app.llm.embeddings import get_embedder
from app.services import memory
from app.services.flaky import flaky_tests
from app.services.metrics import compute_metrics

router = APIRouter(prefix="/api", tags=["insights"])
Db = Annotated[Session, Depends(get_db)]


@router.get("/metrics")
def metrics(db: Db, days: Annotated[int, Query(ge=1, le=365)] = 30, repo_id: uuid.UUID | None = None) -> dict[str, Any]:
    return compute_metrics(db, days, repo_id)


@router.get("/flaky-tests")
def list_flaky_tests(
    db: Db, repo_id: uuid.UUID | None = None, days: Annotated[int, Query(ge=1, le=365)] = 30
) -> list[dict[str, Any]]:
    return [asdict(f) for f in flaky_tests(db, repo_id, days)]


@router.get("/incidents/{incident_id}/related")
def related_incidents(incident_id: uuid.UUID, db: Db) -> dict[str, Any]:
    """Earlier incidents with the same error fingerprint (recurring), and semantically similar ones."""
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")
    recurring = db.scalars(
        select(Incident)
        .where(Incident.fingerprint == incident.fingerprint, Incident.id != incident.id)
        .order_by(Incident.created_at.desc())
        .limit(10)
    ).all()

    embedder = get_embedder()
    own = db.scalar(select(IncidentMemory).where(IncidentMemory.incident_id == incident_id))
    vector = own.embedding if own is not None and own.embedding_model == embedder.name else None
    failure = incident.failures[0] if incident.failures else None
    text = memory.memory_text(failure.primary_error if failure else None, failure.error_signature if failure else None)
    similar = memory.search(db, embedder, text, limit=6, exclude=incident_id, vector=vector)
    recurring_ids = {i.id for i in recurring}
    return {
        "recurring": [
            {
                "id": str(i.id),
                "status": i.status,
                "outcome": i.outcome,
                "category": i.category,
                "summary": i.summary,
                "created_at": i.created_at.isoformat(),
            }
            for i in recurring
        ],
        "similar": [
            {**asdict(s), "incident_id": str(s.incident_id), "created_at": s.created_at.isoformat()}
            for s in similar
            if s.incident_id not in recurring_ids and s.score >= 0.5
        ],
    }
