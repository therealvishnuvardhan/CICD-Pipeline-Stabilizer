"""Human review of agent patches: approve (opens a PR), reject, or regenerate with feedback."""

import uuid
from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.patching import PatchError, build_patch
from app.api.schemas import AuditOut
from app.auth import current_actor
from app.config import get_settings
from app.db.models import Approval, AuditLog, Incident, IncidentStatus, Outcome, PatchProposal, PatchStatus
from app.db.session import get_db
from app.events import publish
from app.llm import llm_configured
from app.providers import get_provider
from app.providers.base import RepoRef
from app.providers.github.client import GitHubError
from app.sandbox.status import sandbox_status
from app.services.memory import close_incident
from app.services.repo_settings import risk_allowed, settings_of
from app.tracing import tracing_enabled

router = APIRouter(prefix="/api", tags=["review"])

Actor = Annotated[str, Depends(current_actor)]
Db = Annotated[Session, Depends(get_db)]


class ReviewRequest(BaseModel):
    decision: Literal["approve", "reject", "regenerate"]
    patch_id: uuid.UUID | None = None  # the version being reviewed; must be the latest proposal
    feedback: str | None = Field(default=None, max_length=4000)
    files: dict[str, str] | None = None  # approve with edits: path -> full new content


def get_resume_enqueuer() -> Callable[[str, dict[str, Any]], None]:
    from workers.tasks import resume_incident

    return lambda incident_id, review: resume_incident.delay(incident_id, review)


ResumeEnqueuer = Annotated[Callable[[str, dict[str, Any]], None], Depends(get_resume_enqueuer)]


def _latest_patch(db: Session, incident_id: uuid.UUID) -> PatchProposal | None:
    return db.scalars(
        select(PatchProposal).where(PatchProposal.incident_id == incident_id).order_by(PatchProposal.version.desc())
    ).first()


@router.post("/incidents/{incident_id}/review", status_code=status.HTTP_202_ACCEPTED)
def review_incident(
    incident_id: uuid.UUID, body: ReviewRequest, db: Db, actor: Actor, enqueue: ResumeEnqueuer
) -> dict[str, str]:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")
    if incident.status != IncidentStatus.AWAITING_REVIEW:
        raise HTTPException(status.HTTP_409_CONFLICT, f"The incident is {incident.status}, not awaiting review")

    latest = _latest_patch(db, incident_id)
    proposed = latest if latest is not None and latest.status == PatchStatus.PROPOSED else None
    if body.patch_id and (proposed is None or proposed.id != body.patch_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "A newer patch exists; reload and review that one")

    edited_diff = None
    if body.decision == "approve":
        if proposed is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "There is no proposed patch to approve")
        policy = settings_of(incident.repository)
        if not risk_allowed(policy, proposed.risk_level):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"This {proposed.risk_level}-risk patch is above the repository's risk policy "
                f"(max {policy.max_risk}). Apply it by hand or change the policy in the repository settings.",
            )
        if body.files:
            settings = get_settings()
            originals = {f["path"]: f["original"] for f in proposed.files}
            unknown = set(body.files) - set(originals)
            if unknown:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, f"Only the patched files can be edited: {sorted(unknown)}"
                )
            try:
                edited = build_patch(
                    originals,
                    body.files,
                    proposed.risk_level or "medium",
                    settings.patch_max_files,
                    settings.patch_max_changed_lines,
                )
            except PatchError as exc:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
            edited_diff = edited.diff if edited.diff != proposed.diff else None
    elif body.decision == "regenerate":
        if not (incident.analysis or {}).get("awaiting_review"):
            raise HTTPException(
                status.HTTP_409_CONFLICT, "This analysis ended with a recommendation; re-analyse the incident instead"
            )
        if not llm_configured():
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "No LLM is configured. Set GEMINI_API_KEY in .env."
            )

    db.add(
        Approval(
            incident_id=incident_id,
            patch_id=proposed.id if proposed else None,
            actor=actor,
            decision=body.decision,
            feedback=body.feedback,
            edited_diff=edited_diff,
        )
    )
    db.add(
        AuditLog(
            actor=actor,
            action=f"patch.{body.decision}",
            target=str(incident_id),
            details={"patch_version": proposed.version if proposed else None, "edited": bool(edited_diff)},
        )
    )
    analysis = {k: v for k, v in (incident.analysis or {}).items() if k not in {"pr_error", "error"}}

    if body.decision == "reject":
        if proposed is not None:
            proposed.status = PatchStatus.REJECTED
        incident.status = IncidentStatus.REJECTED
        incident.analysis = {**analysis, "rejected_by": actor, "rejection_reason": body.feedback}
        close_incident(db, incident, Outcome.PATCH_REJECTED)
        db.commit()
        publish("incident.updated", incident_id=incident_id)
        return {"status": "rejected"}

    review: dict[str, Any] = {"decision": body.decision, "actor": actor, "feedback": body.feedback}
    if body.decision == "approve":
        assert proposed is not None
        review.update(
            {
                "patch_id": str(proposed.id),
                "patch_version": proposed.version,
                "files": body.files if edited_diff else None,
            }
        )
        incident.status = IncidentStatus.APPROVED
    else:
        incident.status = IncidentStatus.ANALYZING
    steps = [*analysis.get("steps", []), {"node": "queued", "message": "Waiting for a worker", "at": ""}]
    incident.analysis = {**analysis, "steps": steps}
    db.commit()
    enqueue(str(incident_id), review)
    publish("incident.updated", incident_id=incident_id)
    return {"status": "queued"}


@router.post("/incidents/{incident_id}/resolve")
def resolve_incident(incident_id: uuid.UUID, db: Db, actor: Actor) -> dict[str, str]:
    """Close an incident by hand (e.g. fixed elsewhere, or a recommendation was followed)."""
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")
    incident.status = IncidentStatus.RESOLVED
    close_incident(db, incident, Outcome.RESOLVED_MANUALLY)
    db.add(AuditLog(actor=actor, action="incident.resolved", target=str(incident_id), details={}))
    db.commit()
    publish("incident.updated", incident_id=incident_id)
    return {"status": "resolved"}


@router.post("/incidents/{incident_id}/rerun")
def rerun_failed_jobs(incident_id: uuid.UUID, db: Db, actor: Actor) -> dict[str, str]:
    """Re-run the failed jobs of the latest failing run: the usual answer to flaky tests and infra blips."""
    incident = db.get(Incident, incident_id)
    if incident is None or not incident.failures:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")
    run = incident.failures[0].run
    repo = incident.repository
    provider = get_provider(repo.provider, repo.installation_id)
    try:
        provider.rerun_failed_jobs(RepoRef(repo.provider, repo.owner, repo.name), run.provider_run_id)
    except GitHubError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"GitHub refused the re-run: {exc}") from exc
    finally:
        provider.close()
    db.add(AuditLog(actor=actor, action="run.rerun", target=str(incident_id), details={"run_id": run.provider_run_id}))
    db.commit()
    return {"status": "rerun requested"}


@router.get("/audit", response_model=list[AuditOut])
def audit_log(db: Db, target: str | None = None, limit: Annotated[int, Query(ge=1, le=500)] = 100) -> list[AuditLog]:
    q = select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)
    if target:
        q = q.where(AuditLog.target == target)
    return list(db.scalars(q).all())


@router.get("/settings")
def current_settings() -> dict[str, Any]:
    """What is configured, for the Settings page. Never returns secret values, only whether they are set."""
    from app.auth import auth_enabled

    s = get_settings()
    github_mode = "app" if s.github_app_id and s.github_app_private_key_path else "token" if s.github_token else None
    return {
        "llm": {
            "provider": s.llm_provider,
            "configured": llm_configured(),
            "model_fast": s.gemini_model_fast,
            "model_smart": s.gemini_model_smart,
            "requests_per_minute": s.gemini_rpm,
            "auto_analyze": s.auto_analyze,
        },
        "github": {
            "mode": github_mode,
            "webhook_secret_set": bool(s.github_webhook_secret and s.github_webhook_secret.get_secret_value()),
            "poll_interval_seconds": s.poll_interval_seconds,
            "pr_label": s.pr_label,
        },
        "patch_policy": {
            "max_files": s.patch_max_files,
            "max_changed_lines": s.patch_max_changed_lines,
            "max_attempts": s.agent_max_patch_attempts,
            "max_tool_calls": s.agent_max_tool_calls,
        },
        "sign_in": {"enabled": auth_enabled(), "allowed_users": len(s.allowed_github_users)},
        "notifications": {"configured": bool(s.notify_webhook_url and s.notify_webhook_url.get_secret_value())},
        "tracing": {"langsmith": tracing_enabled(), "project": s.langsmith_project},
        "validation": {
            "mode": s.validation_mode,
            "sandbox_available": sandbox_status() if s.validation_mode == "sandbox" else None,
            "timeout_seconds": s.sandbox_timeout_seconds
            if s.validation_mode == "sandbox"
            else s.ci_validation_timeout_seconds,
            "memory": s.sandbox_memory,
            "cpus": s.sandbox_cpus,
            "network": s.sandbox_network,
        },
    }
