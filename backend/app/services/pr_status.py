"""Keep pull requests opened by the tool in sync with GitHub: CI result on the fix branch and merge state.

Called from webhooks (pull_request / workflow_run / check_suite on a fix branch) and from a periodic poll,
so it is idempotent: it only writes, publishes and notifies when something actually changed.
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditLog, Incident, IncidentStatus, Outcome, PullRequest
from app.events import publish
from app.log import get_logger
from app.notify import notify
from app.providers.base import Provider, RepoRef
from app.services.memory import close_incident, set_outcome

log = get_logger(__name__)

_FAILED = {"failure", "timed_out", "cancelled", "action_required", "startup_failure"}
_PASSED = {"success", "neutral", "skipped"}


def aggregate_checks(checks: list[dict[str, str | None]]) -> str:
    """One status for a commit: failure if any check failed, pending while any runs, else success."""
    if not checks:
        return "pending"
    if any(c.get("conclusion") in _FAILED for c in checks):
        return "failure"
    if any(c.get("status") != "completed" for c in checks):
        return "pending"
    return "success" if all(c.get("conclusion") in _PASSED for c in checks) else "pending"


def refresh_pull_request(session: Session, provider: Provider, pr: PullRequest) -> bool:
    # A webhook burst (check_suite + workflow_run + pull_request) refreshes the same PR concurrently.
    # Lock the row so only one of them records each change.
    session.refresh(pr, with_for_update=True)
    incident = session.get(Incident, pr.incident_id)
    assert incident is not None
    repo = incident.repository
    ref = RepoRef(repo.provider, repo.owner, repo.name)

    data = provider.get_pull_request(ref, pr.provider_pr_number)
    head_sha = data.get("head", {}).get("sha") or pr.head_sha
    checks = provider.get_check_runs(ref, head_sha) if head_sha else []
    ci_status = aggregate_checks(checks)
    merged = bool(data.get("merged"))
    state = "merged" if merged else str(data.get("state", "open"))

    by_name = {c["name"]: c.get("conclusion") or c.get("status") for c in checks}
    current = (ci_status, state, head_sha, merged, by_name)
    if current == (pr.ci_status, pr.state, pr.head_sha, pr.merged, pr.checks or {}):
        return False

    previous_ci, previous_state = pr.ci_status, pr.state
    pr.head_sha = head_sha
    pr.ci_status = ci_status
    pr.checks = by_name
    pr.state = state
    pr.merged = merged
    link = f"/incidents/{incident.id}"

    if state != "open" and previous_state == "open":
        pr.closed_at = datetime.now(UTC)
        if merged:
            incident.status = IncidentStatus.RESOLVED
            close_incident(session, incident, Outcome.FIXED_BY_PR)
            notify(f"Fix merged for {repo.full_name}: {pr.url}", link)
        else:
            incident.status = IncidentStatus.AWAITING_REVIEW  # the reviewer can regenerate or close it
            set_outcome(session, incident.id, "closed")
            incident.analysis = {
                **(incident.analysis or {}),
                "pr_error": "The pull request was closed without merging.",
            }
        session.add(AuditLog(actor="github", action=f"pr.{state}", target=str(incident.id), details={"url": pr.url}))
    elif ci_status != previous_ci and ci_status in {"success", "failure"}:
        session.add(
            AuditLog(actor="github", action=f"pr.ci_{ci_status}", target=str(incident.id), details={"url": pr.url})
        )
        if ci_status == "failure":
            notify(f"CI failed on the fix pull request for {repo.full_name}: {pr.url}", link)

    session.commit()
    publish("incident.updated", incident_id=incident.id)
    log.info("pr.refreshed", number=pr.provider_pr_number, ci=ci_status, state=state)
    return True


def open_pull_requests(session: Session, branch: str | None = None) -> list[PullRequest]:
    q = select(PullRequest).where(PullRequest.state == "open")
    if branch:
        q = q.where(PullRequest.branch == branch)
    return list(session.scalars(q).all())
