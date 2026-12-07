"""Phase 4: error handling. LLM and GitHub retries, readable failure reasons, stuck-incident recovery."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db.models import Incident, IncidentStatus
from app.errors import LLMQuotaExceededError, LLMUnavailableError, describe_failure, retry_after_seconds
from app.llm.runtime import with_retries
from app.providers.base import RepoRef
from app.providers.github.client import GitHubClient, GitHubError
from app.services.analysis import run_analysis
from app.services.ingest import ingest_run
from tests.fakes import FakeProvider
from tests.fixtures.github_logs import CASES
from tests.test_agent import ScriptedLLM

REPO = RepoRef("github", "octo", "app")


@pytest.fixture
def retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MAX_RETRIES", "3")
    monkeypatch.setenv("GITHUB_MAX_RETRIES", "2")
    get_settings.cache_clear()


class Flaky:
    def __init__(self, errors: list[Exception], result: str = "ok"):
        self.errors, self.result, self.calls = errors, result, 0

    def __call__(self) -> str:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return self.result


def test_llm_calls_retry_transient_errors(retries: None) -> None:
    waits: list[float] = []
    call = Flaky([RuntimeError("503 UNAVAILABLE"), RuntimeError("429 Please retry in 7.5s")])
    assert with_retries(call, "x", sleep=waits.append) == "ok"
    assert call.calls == 3 and waits[1] == 7.5  # the provider's own retry hint is honoured


def test_llm_daily_quota_is_not_retried(retries: None) -> None:
    call = Flaky([RuntimeError("429 RESOURCE_EXHAUSTED: GenerateRequestsPerDayPerProjectPerModel-FreeTier")])
    with pytest.raises(LLMQuotaExceededError):
        with_retries(call, "x", sleep=lambda _: None)
    assert call.calls == 1


def test_llm_gives_up_after_the_retry_budget(retries: None) -> None:
    call = Flaky([RuntimeError("500 INTERNAL")] * 10)
    with pytest.raises(LLMUnavailableError, match="after 4 attempts"):
        with_retries(call, "x", sleep=lambda _: None)


def test_llm_logic_errors_are_not_retried(retries: None) -> None:
    call = Flaky([ValueError("bad schema")])
    with pytest.raises(ValueError):
        with_retries(call, "x", sleep=lambda _: None)
    assert call.calls == 1


def test_retry_hint_parsing() -> None:
    assert retry_after_seconds(RuntimeError("Please retry in 23.4s.")) == 23.4
    assert retry_after_seconds(RuntimeError("{'retryDelay': '41s'}")) == 41
    assert retry_after_seconds(RuntimeError("no hint")) is None


def _client(responses: list[httpx.Response | Exception], waits: list[float]) -> tuple[GitHubClient, list[str]]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return GitHubClient(transport=httpx.MockTransport(handler), sleep=waits.append), seen


def test_github_reads_retry_server_and_network_errors(retries: None) -> None:
    waits: list[float] = []
    client, seen = _client(
        [httpx.ConnectError("boom"), httpx.Response(502), httpx.Response(200, json={"default_branch": "main"})], waits
    )
    assert client.get_repo(REPO)["default_branch"] == "main"
    assert seen == ["GET", "GET", "GET"] and len(waits) == 2


def test_github_writes_are_not_repeated_on_server_errors(retries: None) -> None:
    client, seen = _client([httpx.Response(502, json={"message": "bad gateway"})], [])
    with pytest.raises(GitHubError):
        client.add_labels(REPO, 1, ["x"])
    assert seen == ["POST"]


def test_github_rate_limits_wait_for_the_reset(retries: None) -> None:
    waits: list[float] = []
    limited = httpx.Response(403, headers={"x-ratelimit-remaining": "0", "retry-after": "12"}, json={"message": "x"})
    client, seen = _client([limited, httpx.Response(200, json={})], waits)
    client.add_labels(REPO, 1, ["x"])
    assert seen == ["POST", "POST"] and waits == [12.0]


class Shape(BaseModel):
    n: int


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (LLMQuotaExceededError("daily"), "llm_quota"),
        (LLMUnavailableError("503"), "llm_unavailable"),
        (GitHubError(401, "Bad credentials"), "github_auth"),
        (GitHubError(403, "Resource not accessible"), "github_forbidden"),
        (GitHubError(503, "unavailable"), "github_unavailable"),
        (type("SoftTimeLimitExceeded", (Exception,), {})(), "timeout"),
        (httpx.ConnectError("connection refused"), "network"),
        (KeyError("x"), "internal"),
    ],
)
def test_failures_get_readable_reasons(exc: Exception, code: str) -> None:
    assert describe_failure(exc)[0] == code


def test_malformed_model_output_has_a_reason() -> None:
    with pytest.raises(ValidationError) as info:
        Shape.model_validate({"n": "x"})
    assert describe_failure(info.value)[0] == "llm_bad_output"


def _incident(session_factory: sessionmaker[Session]) -> tuple[FakeProvider, uuid.UUID]:
    gh = FakeProvider(files={"tests/test_core.py": "x"})
    gh.add_failed_run(1, CASES[0].log)
    with session_factory() as s:
        return gh, ingest_run(s, gh, REPO, 1).created[0]


def test_failed_analysis_records_the_reason(session_factory: sessionmaker[Session]) -> None:
    gh, incident_id = _incident(session_factory)
    incident = run_analysis(session_factory, incident_id, gh, ScriptedLLM([LLMQuotaExceededError("PerDay limit")]))
    assert incident.status == IncidentStatus.FAILED and incident.analysis is not None
    assert incident.analysis["error_code"] == "llm_quota" and "quota" in incident.analysis["error"]


def test_stuck_incidents_are_reaped(session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch) -> None:
    import workers.tasks

    _, incident_id = _incident(session_factory)
    with session_factory() as s:
        inc = s.get(Incident, incident_id)
        assert inc is not None
        inc.status = IncidentStatus.ANALYZING
        s.commit()
        inc.updated_at = datetime.now(UTC) - timedelta(hours=3)
        s.commit()
    monkeypatch.setattr(workers.tasks, "get_sessionmaker", lambda: session_factory)
    monkeypatch.setattr(workers.tasks, "publish", lambda *a, **k: None)

    assert workers.tasks.reap_stuck_incidents() == 1
    with session_factory() as s:
        inc = s.get(Incident, incident_id)
        assert inc is not None and inc.status == IncidentStatus.FAILED
        assert (inc.analysis or {})["error_code"] == "interrupted"


def test_runs_on_stabilizer_branches_never_become_incidents(session_factory: sessionmaker[Session]) -> None:
    from dataclasses import replace

    gh = FakeProvider()
    gh.add_failed_run(1, CASES[0].log)
    gh.runs[1] = replace(gh.runs[1], branch="stabilizer/validate-1234abcd-1")
    with session_factory() as s:
        result: Any = ingest_run(s, gh, REPO, 1)
    assert result.created == [] and "stabilizer" in result.skipped
