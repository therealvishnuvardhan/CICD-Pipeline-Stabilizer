"""Background tasks: webhook processing, run ingestion, and the polling fallback."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.config import get_settings
from app.db.models import Incident, IncidentStatus, PipelineRun, PullRequest, Repository, WebhookDelivery
from app.db.session import get_sessionmaker
from app.events import publish
from app.llm import llm_configured
from app.log import get_logger
from app.providers import get_provider
from app.providers.base import RepoRef
from app.providers.github.client import GitHubError, run_info_from_payload
from app.services.flaky import record_green_run
from app.services.ingest import FAILED_CONCLUSIONS, ingest_run, upsert_repository
from app.services.pr_status import open_pull_requests, refresh_pull_request
from app.services.pull_requests import is_fix_branch
from app.services.repo_settings import budget_exceeded, settings_of, skip_reason
from workers.celery_app import celery_app

log = get_logger(__name__)
_LIMIT = get_settings().analysis_time_limit_seconds


def summarize_workflow_failure(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Return the key facts of a failed `workflow_run`, or None if this event is not a failure."""
    run = payload.get("workflow_run") or {}
    if payload.get("action") != "completed" or run.get("conclusion") not in FAILED_CONCLUSIONS:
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


def _fix_branch_of(event: str, payload: dict[str, Any]) -> str | None:
    branch = None
    if event == "workflow_run":
        branch = (payload.get("workflow_run") or {}).get("head_branch")
    elif event == "check_suite":
        branch = (payload.get("check_suite") or {}).get("head_branch")
    elif event == "pull_request":
        branch = ((payload.get("pull_request") or {}).get("head") or {}).get("ref")
    return branch if is_fix_branch(branch) else None


def _register_installation_repos(payload: dict[str, Any]) -> int:
    installation_id = (payload.get("installation") or {}).get("id")
    repos = payload.get("repositories") or payload.get("repositories_added") or []
    session = get_sessionmaker()()
    try:
        for r in repos:
            owner, name = r["full_name"].split("/", 1)
            upsert_repository(session, RepoRef("github", owner, name), installation_id)
        session.commit()
    finally:
        session.close()
    return len(repos)


@celery_app.task(name="webhooks.process_delivery", bind=True, max_retries=3, default_retry_delay=10)
def process_webhook_delivery(self: Any, delivery_pk: str) -> dict[str, Any] | None:
    session = get_sessionmaker()()
    try:
        delivery = session.get(WebhookDelivery, uuid.UUID(delivery_pk))
        if delivery is None:
            log.warning("webhook.delivery_missing", delivery_pk=delivery_pk)
            return None

        failure = None
        fix_branch = _fix_branch_of(delivery.event, delivery.payload)
        if fix_branch:
            # CI or review activity on one of our own fix branches: update the PR, never open a new incident
            refresh_fix_branch.delay(fix_branch)
            log.info("fix_branch.activity", gh_event=delivery.event, branch=fix_branch)
        elif delivery.event == "workflow_run":
            failure = summarize_workflow_failure(delivery.payload)
            if failure:
                log.info("pipeline.failure_detected", **failure)
                owner, name = failure["repo"].split("/", 1)
                installation_id = (delivery.payload.get("installation") or {}).get("id")
                ingest_failed_run.delay("github", owner, name, failure["run_id"], installation_id)
            elif _is_green(delivery.payload):
                record_green_run_task.delay(
                    delivery.payload["repository"]["full_name"], delivery.payload["workflow_run"]
                )
            else:
                log.info("workflow_run.ignored", action=delivery.action)
        elif delivery.event in {"installation", "installation_repositories"} and delivery.action in {
            "created",
            "added",
        }:
            count = _register_installation_repos(delivery.payload)
            log.info("installation.repos_registered", count=count)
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


@celery_app.task(name="runs.ingest", bind=True, max_retries=3, default_retry_delay=30)
def ingest_failed_run(
    self: Any, provider: str, owner: str, name: str, run_id: int, installation_id: int | None = None
) -> dict[str, Any]:
    session = get_sessionmaker()()
    client = get_provider(provider, installation_id)
    try:
        result = ingest_run(session, client, RepoRef(provider, owner, name), run_id, installation_id)
        if result.created and llm_configured():
            _auto_analyze(session, result.created)
        return {
            "skipped": result.skipped,
            "created": [str(i) for i in result.created],
            "updated": [str(i) for i in result.updated],
        }
    except GitHubError as exc:
        session.rollback()
        if exc.status in {401, 403, 404}:  # retrying will not help: missing access or deleted run
            log.error("ingest.github_access_error", repo=f"{owner}/{name}", run_id=run_id, error=str(exc))
            return {"skipped": str(exc), "created": [], "updated": []}
        raise self.retry(exc=exc) from exc
    except Exception as exc:
        session.rollback()
        log.exception("ingest.failed", repo=f"{owner}/{name}", run_id=run_id)
        raise self.retry(exc=exc) from exc
    finally:
        client.close()
        session.close()


def _is_green(payload: dict[str, Any]) -> bool:
    run = payload.get("workflow_run") or {}
    return payload.get("action") == "completed" and run.get("conclusion") == "success" and bool(run.get("head_sha"))


def _auto_analyze(session: Any, incident_ids: list[uuid.UUID]) -> None:
    """Queue analysis for new incidents, following the repository's auto-analyse setting and LLM budget."""
    for incident_id in incident_ids:
        incident = session.get(Incident, incident_id)
        if incident is None:
            continue
        repo = incident.repository
        enabled = settings_of(repo).auto_analyze
        if not (get_settings().auto_analyze if enabled is None else enabled):
            continue
        over = budget_exceeded(session, repo)
        if over:
            incident.analysis = {**(incident.analysis or {}), "notice": over}
            session.commit()
            publish("incident.updated", incident_id=incident_id)
            log.info("analysis.budget_exceeded", repo=repo.full_name)
            continue
        analyze_incident.delay(str(incident_id))


@celery_app.task(name="runs.record_green")
def record_green_run_task(full_name: str, run_payload: dict[str, Any]) -> int:
    """A workflow passed: counts towards the failure rate, and a green re-run of a failed commit marks its
    failed tests as flaky. Only for connected repositories."""
    info = run_info_from_payload(run_payload)
    if info.branch and info.branch.startswith("stabilizer/"):
        return 0
    owner, name = full_name.split("/", 1)
    with get_sessionmaker()() as session:
        repo = session.scalar(select(Repository).where(Repository.owner == owner, Repository.name == name))
        if repo is None or not repo.enabled:
            return 0
        if skip_reason(settings_of(repo), info.branch, info.workflow_name, info.workflow_path):
            return 0
        affected = record_green_run(session, repo, info)
        session.commit()
    for incident_id in affected:
        publish("incident.updated", incident_id=incident_id)
    return len(affected)


@celery_app.task(name="runs.poll")
def poll_failed_runs() -> int:
    """Fallback for missed webhooks: queue recent failed runs we have not ingested yet."""
    settings = get_settings()
    since = datetime.now(UTC) - timedelta(hours=settings.poll_lookback_hours)
    queued = 0
    session = get_sessionmaker()()
    try:
        repos = session.scalars(select(Repository).where(Repository.enabled.is_(True))).all()
        for repo in repos:
            client = get_provider(repo.provider, repo.installation_id)
            try:
                runs = client.list_failed_runs(RepoRef(repo.provider, repo.owner, repo.name), since)
            except Exception as exc:
                log.warning("poll.repo_failed", repo=repo.full_name, error=str(exc))
                continue
            finally:
                client.close()
            for run in runs:
                seen = session.scalar(
                    select(PipelineRun.id).where(
                        PipelineRun.repository_id == repo.id,
                        PipelineRun.provider_run_id == run.run_id,
                        PipelineRun.run_attempt == run.run_attempt,
                    )
                )
                if seen is None:
                    ingest_failed_run.delay(repo.provider, repo.owner, repo.name, run.run_id, repo.installation_id)
                    queued += 1
    finally:
        session.close()
    if queued:
        log.info("poll.queued", count=queued)
    return queued


@celery_app.task(
    name="incidents.analyze",
    bind=True,
    max_retries=2,
    default_retry_delay=60,
    soft_time_limit=_LIMIT,
    time_limit=_LIMIT + 120,
)
def analyze_incident(self: Any, incident_id: str) -> dict[str, Any]:
    from app.llm.runtime import LangChainRuntime
    from app.services.analysis import run_analysis

    sessions = get_sessionmaker()
    with sessions() as session:
        incident = session.get(Incident, uuid.UUID(incident_id))
        if incident is None:
            return {"status": "missing"}
        repo = incident.repository
        provider_name, installation_id = repo.provider, repo.installation_id
    client = get_provider(provider_name, installation_id)
    try:
        result = run_analysis(sessions, uuid.UUID(incident_id), client, LangChainRuntime())
        return {"status": result.status, "category": result.category}
    finally:
        client.close()


@celery_app.task(name="incidents.resume", bind=True, max_retries=0, soft_time_limit=_LIMIT, time_limit=_LIMIT + 120)
def resume_incident(self: Any, incident_id: str, review: dict[str, Any]) -> dict[str, Any]:
    """Continue a paused analysis with the reviewer's decision (approve -> PR, regenerate -> new patch)."""
    from app.llm.runtime import LangChainRuntime
    from app.services.analysis import resume_analysis

    sessions = get_sessionmaker()
    with sessions() as session:
        incident = session.get(Incident, uuid.UUID(incident_id))
        if incident is None:
            return {"status": "missing"}
        repo = incident.repository
        provider_name, installation_id = repo.provider, repo.installation_id
    client = get_provider(provider_name, installation_id)
    try:
        result = resume_analysis(sessions, uuid.UUID(incident_id), client, LangChainRuntime(), review)
        return {"status": result.status}
    finally:
        client.close()


def _refresh(prs: list[PullRequest], session: Any) -> int:
    changed = 0
    for pr in prs:
        repo = session.get(Incident, pr.incident_id).repository
        client = get_provider(repo.provider, repo.installation_id)
        try:
            changed += refresh_pull_request(session, client, pr)
        except Exception as exc:
            session.rollback()
            log.warning("pr.refresh_failed", number=pr.provider_pr_number, error=str(exc))
        finally:
            client.close()
    return changed


@celery_app.task(name="prs.refresh_branch")
def refresh_fix_branch(branch: str) -> int:
    with get_sessionmaker()() as session:
        return _refresh(open_pull_requests(session, branch), session)


@celery_app.task(name="prs.refresh")
def refresh_open_pull_requests() -> int:
    """Fallback for missed webhooks: sync CI status and merge state of every open fix PR."""
    with get_sessionmaker()() as session:
        return _refresh(open_pull_requests(session), session)


@celery_app.task(name="incidents.reap_stuck")
def reap_stuck_incidents() -> int:
    """Incidents left 'analyzing' / 'approved' by a crashed or restarted worker get a clear final state."""
    cutoff = datetime.now(UTC) - timedelta(seconds=_LIMIT + 300)
    reaped = 0
    with get_sessionmaker()() as session:
        stuck = session.scalars(
            select(Incident).where(
                Incident.status.in_([IncidentStatus.ANALYZING, IncidentStatus.APPROVED]), Incident.updated_at < cutoff
            )
        ).all()
        for inc in stuck:
            reason = "The analysis was interrupted (the worker stopped or it ran past the time limit). Try again."
            if inc.status == IncidentStatus.APPROVED:  # the patch is still there; only opening the PR stopped
                inc.status = IncidentStatus.AWAITING_REVIEW
                inc.analysis = {**(inc.analysis or {}), "pr_error": reason}
            else:
                inc.status = IncidentStatus.FAILED
                inc.analysis = {**(inc.analysis or {}), "error": reason, "error_code": "interrupted"}
            reaped += 1
        session.commit()
    for inc in stuck:
        publish("incident.updated", incident_id=inc.id)
    if reaped:
        log.warning("incidents.reaped", count=reaped)
    return reaped


@celery_app.task(name="system.sandbox_status")
def sandbox_status() -> bool:
    """Record whether this worker can reach Docker, for the Settings page (the API has no Docker access)."""
    from app.sandbox.runner import DockerSandbox
    from app.sandbox.status import record_sandbox_status

    available = get_settings().validation_mode != "sandbox" or DockerSandbox().available()
    record_sandbox_status(available)
    return available


@celery_app.task(name="system.ping")
def ping() -> str:
    return "pong"
