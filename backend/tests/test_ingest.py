from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import FailureEvent, Incident, IncidentStatus, PipelineRun, Repository
from app.providers.base import RepoRef
from app.services.ingest import ingest_run
from app.storage import read_log
from tests.fakes import FakeProvider
from tests.fixtures.github_logs import CASES

REPO = RepoRef("github", "octo", "app")
ASSERTION = CASES[0].log
IMPORT_ERROR = CASES[1].log


def count(session: Session, model: Any) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


def test_failed_run_creates_run_failure_and_incident(session: Session, events: list[Any]) -> None:
    gh = FakeProvider()
    gh.add_failed_run(1, ASSERTION)

    result = ingest_run(session, gh, REPO, 1)

    assert len(result.created) == 1
    incident = session.get(Incident, result.created[0])
    assert incident is not None
    assert incident.status == IncidentStatus.NEW
    assert incident.category == "code_bug"
    assert incident.summary == "test: FAILED tests/test_core.py::test_add - assert 5 == 6"
    failure = session.scalars(select(FailureEvent)).one()
    assert failure.step_name == "Test"
    assert any(e and e["hl"] for e in failure.excerpt)
    assert failure.log_path and "assert 5 == 6" in (read_log(failure.log_path) or "")
    assert count(session, Repository) == 1 and count(session, PipelineRun) == 1
    assert events[0][0] == "incident.created"


def test_same_error_in_a_later_run_joins_the_open_incident(session: Session) -> None:
    gh = FakeProvider()
    gh.add_failed_run(1, ASSERTION, sha="aaa")
    gh.add_failed_run(2, ASSERTION.replace("2026-12-05T10:", "2026-12-06T08:"), sha="bbb")

    first = ingest_run(session, gh, REPO, 1)
    second = ingest_run(session, gh, REPO, 2)

    assert second.created == [] and second.updated == first.created
    assert count(session, Incident) == 1
    incident = session.get(Incident, first.created[0])
    assert incident is not None and incident.occurrences == 2
    assert count(session, FailureEvent) == 2


def test_different_error_creates_a_new_incident(session: Session) -> None:
    gh = FakeProvider()
    gh.add_failed_run(1, ASSERTION)
    gh.add_failed_run(2, IMPORT_ERROR)
    ingest_run(session, gh, REPO, 1)
    ingest_run(session, gh, REPO, 2)
    assert count(session, Incident) == 2


def test_resolved_incident_is_not_reopened(session: Session) -> None:
    gh = FakeProvider()
    gh.add_failed_run(1, ASSERTION)
    gh.add_failed_run(2, ASSERTION)
    first = ingest_run(session, gh, REPO, 1)
    incident = session.get(Incident, first.created[0])
    assert incident is not None
    incident.status = IncidentStatus.RESOLVED
    session.commit()

    second = ingest_run(session, gh, REPO, 2)
    assert len(second.created) == 1 and second.created != first.created


def test_ingesting_the_same_run_twice_is_a_no_op(session: Session) -> None:
    gh = FakeProvider()
    gh.add_failed_run(1, ASSERTION)
    ingest_run(session, gh, REPO, 1)
    again = ingest_run(session, gh, REPO, 1)
    assert again.skipped == "already ingested"
    assert count(session, FailureEvent) == 1
    assert gh.log_requests == 1


def test_successful_run_is_skipped(session: Session) -> None:
    gh = FakeProvider()
    gh.add_failed_run(1, ASSERTION)
    gh.runs[1] = gh.runs[1].__class__(**{**gh.runs[1].__dict__, "conclusion": "success"})
    assert ingest_run(session, gh, REPO, 1).skipped == "run conclusion is 'success'"
    assert count(session, Incident) == 0


def test_disabled_repository_is_skipped(session: Session) -> None:
    gh = FakeProvider()
    gh.add_failed_run(1, ASSERTION)
    session.add(Repository(provider="github", owner="octo", name="app", enabled=False, settings={}))
    session.commit()
    assert ingest_run(session, gh, REPO, 1).skipped == "repository disabled"


def test_startup_failure_without_jobs_is_recorded(session: Session) -> None:
    gh = FakeProvider()
    gh.add_failed_run(1, "")
    gh.runs[1] = gh.runs[1].__class__(**{**gh.runs[1].__dict__, "conclusion": "startup_failure"})
    gh.jobs[1] = []
    result = ingest_run(session, gh, REPO, 1)
    incident = session.get(Incident, result.created[0])
    assert incident is not None and incident.category == "pipeline_config"
