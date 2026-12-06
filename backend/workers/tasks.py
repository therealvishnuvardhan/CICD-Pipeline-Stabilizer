"""Background tasks: webhook processing, run ingestion, and the polling fallback."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.config import get_settings
from app.db.models import Incident, PipelineRun, Repository, WebhookDelivery
from app.db.session import get_sessionmaker
from app.llm import llm_configured
from app.log import get_logger
from app.providers import get_provider
from app.providers.base import RepoRef
from app.providers.github.client import GitHubError
from app.services.ingest import FAILED_CONCLUSIONS, ingest_run, upsert_repository
from workers.celery_app import celery_app

log = get_logger(__name__)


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
        if delivery.event == "workflow_run":
            failure = summarize_workflow_failure(delivery.payload)
            if failure:
                log.info("pipeline.failure_detected", **failure)
                owner, name = failure["repo"].split("/", 1)
                installation_id = (delivery.payload.get("installation") or {}).get("id")
                ingest_failed_run.delay("github", owner, name, failure["run_id"], installation_id)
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
        if result.created and llm_configured() and get_settings().auto_analyze:
            for incident_id in result.created:
                analyze_incident.delay(str(incident_id))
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


@celery_app.task(name="incidents.analyze", bind=True, max_retries=2, default_retry_delay=60)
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


@celery_app.task(name="system.ping")
def ping() -> str:
    return "pong"
