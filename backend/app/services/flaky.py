"""Flaky-test detection.

Failed tests are recorded from each failing job's log (and from JUnit report artifacts). When the same
workflow later passes on the same commit (a re-run, or another trigger), the code did not change, so
every test that failed there is recorded as passed too: a test with both results on one commit is flaky.

flaky score = commits where the test both failed and passed / commits where it failed
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import (
    AuditLog,
    FailureEvent,
    Incident,
    IncidentStatus,
    Outcome,
    PipelineRun,
    Repository,
    TestResult,
)
from app.log import get_logger
from app.providers.base import RunInfo
from app.services.memory import close_incident
from app.triage.testresults import TestCaseResult, quarantine_hint

log = get_logger(__name__)

FAILED = ("failure", "timed_out", "startup_failure")


@dataclass
class FlakyTest:
    repository_id: uuid.UUID
    repo: str
    test_name: str
    framework: str | None
    workflow_name: str
    job_name: str
    failures: int  # commits where it failed
    flips: int  # commits where it failed and passed
    score: float
    last_failed_at: datetime
    quarantine: str


def record_test_results(
    session: Session, repo: Repository, run: PipelineRun, job_name: str, results: list[TestCaseResult]
) -> int:
    for r in results:
        if r.outcome == "skipped":
            continue
        session.add(
            TestResult(
                repository_id=repo.id,
                run_id=run.id,
                commit_sha=run.commit_sha,
                workflow_name=run.workflow_name,
                job_name=job_name[:255],
                test_name=r.name,
                framework=r.framework,
                outcome=r.outcome,
            )
        )
    return len(results)


def record_green_run(session: Session, repo: Repository, info: RunInfo) -> list[uuid.UUID]:
    """A run passed. If the same commit failed this workflow before, those failures were not caused by the
    code: record their tests as passed and close the untouched incidents. Returns affected incident ids."""
    run = session.scalar(
        select(PipelineRun).where(
            PipelineRun.repository_id == repo.id,
            PipelineRun.provider_run_id == info.run_id,
            PipelineRun.run_attempt == info.run_attempt,
        )
    )
    if run is not None:
        return []  # already recorded
    run = PipelineRun(
        repository_id=repo.id,
        provider_run_id=info.run_id,
        run_attempt=info.run_attempt,
        workflow_name=info.workflow_name,
        workflow_path=info.workflow_path,
        commit_sha=info.commit_sha,
        branch=info.branch,
        status=info.status,
        conclusion=info.conclusion,
        url=info.url,
        started_at=info.started_at,
        finished_at=info.finished_at,
    )
    session.add(run)
    session.flush()

    failed_runs = session.scalars(
        select(PipelineRun.id).where(
            PipelineRun.repository_id == repo.id,
            PipelineRun.commit_sha == info.commit_sha,
            PipelineRun.workflow_name == info.workflow_name,
            PipelineRun.conclusion.in_(FAILED),
        )
    ).all()
    if not failed_runs:
        return []

    failed_tests = session.execute(
        select(TestResult.job_name, TestResult.test_name, TestResult.framework)
        .where(TestResult.run_id.in_(failed_runs), TestResult.outcome == "failed")
        .distinct()
    ).all()
    for job_name, test_name, framework in failed_tests:
        session.add(
            TestResult(
                repository_id=repo.id,
                run_id=run.id,
                commit_sha=info.commit_sha,
                workflow_name=info.workflow_name,
                job_name=job_name,
                test_name=test_name,
                framework=framework,
                outcome="passed",
            )
        )

    affected = []
    incidents = session.scalars(
        select(Incident)
        .join(FailureEvent, FailureEvent.incident_id == Incident.id)
        .where(FailureEvent.run_id.in_(failed_runs))
        .distinct()
    ).all()
    for incident in incidents:
        note = {"run_url": info.url, "at": datetime.now(UTC).isoformat(timespec="seconds")}
        incident.analysis = {**(incident.analysis or {}), "passed_on_rerun": note}
        if incident.status in {IncidentStatus.NEW, IncidentStatus.FAILED}:
            # Nobody is working on it and the same code now passes: nothing to fix.
            incident.status = IncidentStatus.RESOLVED
            if incident.category in (None, "unknown", "code_bug"):
                incident.category = "flaky_test" if failed_tests else "infra"
            close_incident(session, incident, Outcome.PASSED_ON_RERUN)
        affected.append(incident.id)
    session.add(
        AuditLog(
            actor="github",
            action="run.passed_on_rerun",
            target=f"{repo.full_name}@{info.commit_sha[:7]}",
            details={"tests": len(failed_tests), "incidents": [str(i) for i in affected]},
        )
    )
    log.info("flaky.green_rerun", repo=repo.full_name, sha=info.commit_sha[:7], tests=len(failed_tests))
    return affected


def flaky_tests(
    session: Session, repository_id: uuid.UUID | None = None, days: int | None = None, names: list[str] | None = None
) -> list[FlakyTest]:
    since = datetime.now(UTC) - timedelta(days=days or get_settings().flaky_window_days)
    q = select(TestResult, Repository.owner, Repository.name).join(Repository).where(TestResult.created_at >= since)
    if repository_id:
        q = q.where(TestResult.repository_id == repository_id)
    if names:
        q = q.where(TestResult.test_name.in_(names))

    failed: dict[tuple[uuid.UUID, str], set[str]] = defaultdict(set)
    passed: dict[tuple[uuid.UUID, str], set[str]] = defaultdict(set)
    latest: dict[tuple[uuid.UUID, str], tuple[TestResult, str]] = {}
    for t, owner, name in session.execute(q):
        key = (t.repository_id, t.test_name)
        (failed if t.outcome == "failed" else passed)[key].add(t.commit_sha)
        if t.outcome == "failed" and (key not in latest or _aware(t.created_at) > _aware(latest[key][0].created_at)):
            latest[key] = (t, f"{owner}/{name}")

    out = []
    for key, shas in failed.items():
        flips = len(shas & passed.get(key, set()))
        if not flips:
            continue
        t, repo = latest[key]
        out.append(
            FlakyTest(
                repository_id=t.repository_id,
                repo=repo,
                test_name=t.test_name,
                framework=t.framework,
                workflow_name=t.workflow_name,
                job_name=t.job_name,
                failures=len(shas),
                flips=flips,
                score=round(flips / len(shas), 2),
                last_failed_at=t.created_at,
                quarantine=quarantine_hint(t.framework),
            )
        )
    return sorted(out, key=lambda f: (f.score, f.flips, _aware(f.last_failed_at)), reverse=True)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite returns naive datetimes


def known_flaky_text(session: Session, repository_id: uuid.UUID, run_id: uuid.UUID, job_name: str) -> str | None:
    """For the agent: which of this job's failing tests are known to be flaky."""
    names = list(
        session.scalars(
            select(TestResult.test_name).where(
                TestResult.run_id == run_id, TestResult.job_name == job_name, TestResult.outcome == "failed"
            )
        ).all()
    )
    if not names:
        return None
    flaky = flaky_tests(session, repository_id, names=names)
    if not flaky:
        return None
    lines = [
        f"- {f.test_name}: failed on {f.failures} commit(s) and passed on re-run on {f.flips} of them"
        f" (flaky score {f.score})"
        for f in flaky
    ]
    others = len(names) - len(flaky)
    if others:
        lines.append(f"- {others} other failing test(s) have no flaky history")
    return "\n".join(lines)
