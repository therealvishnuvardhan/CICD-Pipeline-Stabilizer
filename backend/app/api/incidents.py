"""Incidents, their failures and logs, and dashboard stats."""

import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.schemas import FailureOut, IncidentDetail, IncidentPage, IncidentSummary, Stats
from app.auth import current_actor
from app.db.models import FailureEvent, Incident, IncidentStatus, Repository
from app.db.session import get_db
from app.llm import llm_configured
from app.services.ingest import CLOSED_STATUSES
from app.services.repo_settings import budget_exceeded
from app.storage import read_log

router = APIRouter(prefix="/api", tags=["incidents"])

_LOAD = (
    selectinload(Incident.repository),
    selectinload(Incident.failures).selectinload(FailureEvent.run),
)


def _summary(incident: Incident) -> IncidentSummary:
    out = IncidentSummary.model_validate(incident)
    if incident.failures:
        out.latest_failure = FailureOut.model_validate(incident.failures[0])
    return out


@router.get("/incidents", response_model=IncidentPage)
def list_incidents(
    db: Annotated[Session, Depends(get_db)],
    status_: Annotated[str | None, Query(alias="status")] = None,
    category: str | None = None,
    repo_id: uuid.UUID | None = None,
    open_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> IncidentPage:
    q = select(Incident)
    if status_:
        q = q.where(Incident.status == status_)
    if open_only:
        q = q.where(Incident.status.notin_([s.value for s in CLOSED_STATUSES]))
    if category:
        q = q.where(Incident.category == category)
    if repo_id:
        q = q.where(Incident.repository_id == repo_id)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(q.options(*_LOAD).order_by(Incident.last_seen_at.desc()).limit(limit).offset(offset)).all()
    return IncidentPage(items=[_summary(i) for i in rows], total=total)


@router.get("/incidents/{incident_id}", response_model=IncidentDetail)
def get_incident(incident_id: uuid.UUID, db: Annotated[Session, Depends(get_db)]) -> IncidentDetail:
    incident = db.scalar(
        select(Incident)
        .where(Incident.id == incident_id)
        .options(
            *_LOAD,
            selectinload(Incident.patches),
            selectinload(Incident.pull_requests),
            selectinload(Incident.approvals),
        )
    )
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")
    out = IncidentDetail.model_validate(incident)
    if incident.failures:
        out.latest_failure = FailureOut.model_validate(incident.failures[0])
    return out


def get_analysis_enqueuer() -> Callable[[str], None]:
    from workers.tasks import analyze_incident

    return lambda incident_id: analyze_incident.delay(incident_id)


@router.post("/incidents/{incident_id}/analyze", status_code=status.HTTP_202_ACCEPTED)
def analyze_incident(
    incident_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    enqueue: Annotated[Callable[[str], None], Depends(get_analysis_enqueuer)],
    _actor: Annotated[str, Depends(current_actor)],
) -> dict[str, str]:
    """Queue the agent to diagnose this incident and propose a patch."""
    if not llm_configured():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "No LLM is configured. Set GEMINI_API_KEY in .env.")
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")
    if incident.status in {IncidentStatus.ANALYZING, IncidentStatus.APPROVED}:
        raise HTTPException(status.HTTP_409_CONFLICT, "This incident is already being worked on")
    over = budget_exceeded(db, incident.repository)
    if over:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, over)
    pr = next((p for p in incident.pull_requests if p.state in {"open", "merged"}), None)
    if pr is not None:
        # Re-analysing would diagnose the old failing commit again and propose the same fix a second time.
        # A new failure after the fix opens a new incident instead.
        state = "was merged" if pr.merged else "is open"
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Pull request #{pr.provider_pr_number} for this incident {state}"
        )
    incident.status = IncidentStatus.ANALYZING
    incident.analysis = {"steps": [{"node": "queued", "message": "Waiting for a worker", "at": ""}]}
    db.commit()
    enqueue(str(incident_id))
    return {"status": "queued"}


@router.get("/failures/{failure_id}/log", response_class=PlainTextResponse)
def get_failure_log(failure_id: uuid.UUID, db: Annotated[Session, Depends(get_db)]) -> str:
    failure = db.get(FailureEvent, failure_id)
    if failure is None or not failure.log_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Log not found")
    text = read_log(failure.log_path)
    if text is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Log file is no longer available")
    return text


@router.get("/stats", response_model=Stats)
def stats(db: Annotated[Session, Depends(get_db)]) -> Stats:
    closed = [s.value for s in CLOSED_STATUSES]
    by_status = dict(db.execute(select(Incident.status, func.count()).group_by(Incident.status)).all())
    by_category: dict[str, int] = {}
    rows = db.execute(
        select(Incident.category, func.count()).where(Incident.status.notin_(closed)).group_by(Incident.category)
    ).all()
    for category, n in rows:
        by_category[category or "unknown"] = by_category.get(category or "unknown", 0) + n
    return Stats(
        open_incidents=sum(v for k, v in by_status.items() if k not in closed),
        awaiting_review=by_status.get(IncidentStatus.AWAITING_REVIEW.value, 0),
        total_incidents=sum(by_status.values()),
        repositories=db.scalar(select(func.count(Repository.id))) or 0,
        by_category=by_category,
        by_status=by_status,
    )
