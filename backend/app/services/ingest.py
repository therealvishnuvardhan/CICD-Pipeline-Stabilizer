"""Turn a failed CI run into pipeline_runs, failure_events and incidents.

Idempotent: ingesting the same run attempt twice changes nothing. Failures with the same
fingerprint (repo + workflow + job + error signature) join the open incident instead of creating
a new one, so a recurring error is analysed once.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import AuditLog, FailureEvent, Incident, IncidentStatus, PipelineRun, Repository
from app.events import publish
from app.log import get_logger
from app.providers.base import CIProvider, RepoRef, RunInfo
from app.services.flaky import record_test_results
from app.services.repo_settings import settings_of, skip_reason
from app.storage import log_key, save_log
from app.triage import triage_log
from app.triage.extract import fingerprint
from app.triage.testresults import parse_failed_tests, parse_junit

log = get_logger(__name__)

FAILED_CONCLUSIONS = {"failure", "timed_out", "startup_failure"}
# Incidents in these states are finished: a new occurrence opens a fresh incident.
CLOSED_STATUSES = {IncidentStatus.RESOLVED, IncidentStatus.REJECTED}


@dataclass
class IngestResult:
    run_id: uuid.UUID | None = None
    skipped: str | None = None
    created: list[uuid.UUID] = field(default_factory=list)
    updated: list[uuid.UUID] = field(default_factory=list)


def upsert_repository(
    session: Session, ref: RepoRef, installation_id: int | None = None, default_branch: str | None = None
) -> Repository:
    repo = session.scalar(
        select(Repository).where(
            Repository.provider == ref.provider, Repository.owner == ref.owner, Repository.name == ref.name
        )
    )
    if repo is None:
        repo = Repository(provider=ref.provider, owner=ref.owner, name=ref.name, enabled=True, settings={})
        session.add(repo)
    if installation_id:
        repo.installation_id = installation_id
    if default_branch:
        repo.default_branch = default_branch
    session.flush()
    return repo


def _known_secrets() -> list[str]:
    s = get_settings()
    return [v.get_secret_value() for v in (s.github_token, s.github_webhook_secret, s.gemini_api_key) if v]


def _attach_to_incident(
    session: Session, repo: Repository, fp: str, summary: str, category: str, result: IngestResult
) -> Incident:
    incident = session.scalar(
        select(Incident)
        .where(
            Incident.repository_id == repo.id,
            Incident.fingerprint == fp,
            Incident.status.notin_([s.value for s in CLOSED_STATUSES]),
        )
        .order_by(Incident.created_at.desc())
        .limit(1)
    )
    now = datetime.now(UTC)
    if incident is None:
        incident = Incident(
            repository_id=repo.id,
            fingerprint=fp,
            status=IncidentStatus.NEW,
            category=category,  # heuristic until the agent classifies it (confidence stays empty)
            summary=summary,
            occurrences=1,
            last_seen_at=now,
        )
        session.add(incident)
        session.flush()
        result.created.append(incident.id)
    else:
        incident.occurrences += 1
        incident.last_seen_at = now
        if incident.id not in result.created:
            result.updated.append(incident.id)
    return incident


def ingest_run(
    session: Session, provider: CIProvider, ref: RepoRef, run_id: int, installation_id: int | None = None
) -> IngestResult:
    result = IngestResult()
    repo = upsert_repository(session, ref, installation_id)
    if not repo.enabled:
        session.commit()
        result.skipped = "repository disabled"
        return result

    info: RunInfo = provider.get_run(ref, run_id)
    if info.branch and info.branch.startswith("stabilizer/"):
        # The tool's own fix / validation branches: tracked through their pull request, never as incidents.
        result.skipped = "run on a stabilizer branch"
        session.commit()
        return result
    reason = skip_reason(settings_of(repo), info.branch, info.workflow_name, info.workflow_path)
    if reason:
        result.skipped = reason
        session.commit()
        return result
    if info.conclusion not in FAILED_CONCLUSIONS:
        result.skipped = f"run conclusion is {info.conclusion!r}"
        session.commit()
        return result

    existing = session.scalar(
        select(PipelineRun).where(
            PipelineRun.repository_id == repo.id,
            PipelineRun.provider_run_id == info.run_id,
            PipelineRun.run_attempt == info.run_attempt,
        )
    )
    if existing is not None and existing.failures:
        result.run_id, result.skipped = existing.id, "already ingested"
        return result

    run = existing or PipelineRun(repository_id=repo.id, provider_run_id=info.run_id, run_attempt=info.run_attempt)
    run.workflow_name = info.workflow_name
    run.workflow_path = info.workflow_path
    run.commit_sha = info.commit_sha
    run.branch = info.branch
    run.status = info.status
    run.conclusion = info.conclusion
    run.url = info.url
    run.started_at = info.started_at
    run.finished_at = info.finished_at
    session.add(run)
    session.flush()
    result.run_id = run.id

    jobs = provider.get_failed_jobs(ref, run_id)
    if not jobs:
        # e.g. startup_failure: the workflow file is invalid, so no job ever ran and there is no log.
        signature = f"no_jobs: {info.conclusion}"
        fp = fingerprint(ref.full_name, info.workflow_name, "-", signature)
        summary = (
            f"Workflow '{info.workflow_name}' failed before any job started ({info.conclusion}). "
            "The workflow file is probably invalid."
        )
        incident = _attach_to_incident(session, repo, fp, summary, "pipeline_config", result)
        session.add(
            FailureEvent(
                run_id=run.id,
                incident_id=incident.id,
                job_name="(no jobs)",
                excerpt=[],
                primary_error=summary,
                error_signature=signature,
                fingerprint=fp,
                category_hint="pipeline_config",
            )
        )

    secrets = _known_secrets()
    for job in jobs:
        try:
            raw = provider.get_job_log(ref, job.job_id)
        except Exception as exc:  # logs can expire or be unavailable; still record the failure
            log.warning("ingest.log_unavailable", job=job.name, error=str(exc))
            raw = ""
        triage = triage_log(raw, secrets, max_lines=get_settings().triage_max_excerpt_lines)
        key = save_log(log_key(ref.full_name, info.run_id, info.run_attempt, job.job_id), triage.clean_log)
        fp = fingerprint(ref.full_name, info.workflow_name, job.name, triage.signature)
        summary = f"{job.name}: {triage.primary_error or 'failed'}"[:500]
        incident = _attach_to_incident(session, repo, fp, summary, triage.category_hint.value, result)
        session.add(
            FailureEvent(
                run_id=run.id,
                incident_id=incident.id,
                provider_job_id=job.job_id,
                job_name=job.name,
                job_url=job.url,
                step_name=job.failed_step or triage.section,
                log_path=key,
                excerpt=triage.excerpt_json(),
                primary_error=triage.primary_error,
                error_signature=triage.signature,
                fingerprint=fp,
                category_hint=triage.category_hint.value,
                redactions=triage.redactions,
            )
        )
        record_test_results(session, repo, run, job.name, parse_failed_tests(triage.clean_log))

    try:  # JUnit XML report artifacts, when the workflow uploads them
        for artifact, xml in provider.get_test_reports(ref, run_id):
            record_test_results(session, repo, run, artifact, [t for t in parse_junit(xml) if t.outcome == "failed"])
    except Exception as exc:
        log.info("ingest.test_reports_unavailable", error=str(exc)[:200])

    session.add(
        AuditLog(
            actor="system",
            action="run.ingested",
            target=f"{ref.full_name}#{info.run_id}",
            details={"created": [str(i) for i in result.created], "updated": [str(i) for i in result.updated]},
        )
    )
    session.commit()

    for incident_id in result.created:
        publish("incident.created", incident_id=incident_id, repo=ref.full_name)
    for incident_id in result.updated:
        publish("incident.updated", incident_id=incident_id, repo=ref.full_name)
    log.info(
        "ingest.done", repo=ref.full_name, run_id=info.run_id, created=len(result.created), updated=len(result.updated)
    )
    return result
