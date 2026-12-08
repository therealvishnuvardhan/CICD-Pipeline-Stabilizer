"""Phase 5: outcomes, incident memory, flaky tests, per-repository settings and metrics."""

import io
import uuid
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.tools import RepoTools
from app.db.models import Incident, IncidentMemory, IncidentStatus, LLMUsage, Outcome, Repository, TestResult
from app.llm.embeddings import HashingEmbedder, cosine
from app.providers.base import RepoRef
from app.providers.github.client import GitHubClient
from app.services import memory
from app.services.analysis import resume_analysis, run_analysis
from app.services.flaky import flaky_tests, record_green_run
from app.services.ingest import ingest_run
from app.services.repo_settings import RepoSettings, budget_exceeded, risk_allowed, skip_reason
from app.triage.testresults import parse_failed_tests, parse_junit
from tests.fakes import FakeProvider
from tests.fixtures.github_logs import CASES
from tests.test_agent import CODE_BUG, DIAGNOSIS, GOOD_PATCH, TEST_FILE, ScriptedLLM

REPO = RepoRef("github", "octo", "app")
LOG = CASES[0].log  # pytest: FAILED tests/test_core.py::test_add


def _ingest(session_factory: sessionmaker[Session], gh: FakeProvider, run_id: int = 1) -> uuid.UUID:
    with session_factory() as s:
        return ingest_run(s, gh, REPO, run_id).created[0]


def _gh(**runs: Any) -> FakeProvider:
    gh = FakeProvider(files={"tests/test_core.py": TEST_FILE})
    gh.add_failed_run(1, LOG, **runs)
    return gh


def _repo(session_factory: sessionmaker[Session]) -> Repository:
    with session_factory() as s:
        repo = s.scalar(select(Repository))
        assert repo is not None
        return repo


# --- test result parsing ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("log", "expected"),
    [
        (
            "2026-12-05T10:00:01.1Z FAILED tests/test_a.py::test_x - assert 1 == 2\nERROR tests/b.py::test_y",
            ["tests/test_a.py::test_x", "tests/b.py::test_y"],
        ),
        ("  ● TodoList › completes an item\n  ● Test suite failed to run", ["TodoList › completes an item"]),
        ("✖ adds a todo (1.25ms)\n✖ failing tests:\n✖ adds a todo (1.25ms)", ["adds a todo"]),
        ("not ok 2 - pending only\n", ["pending only"]),
        ("--- FAIL: TestParse (0.00s)\n    --- FAIL: TestParse/empty (0.00s)", ["TestParse", "TestParse/empty"]),
        (" FAIL  src/todo.test.ts > TodoList > adds", ["src/todo.test.ts > TodoList > adds"]),
        ("\x1b[31mFAILED tests/t.py::test_c\x1b[0m", ["tests/t.py::test_c"]),
    ],
)
def test_failed_tests_are_parsed_from_logs(log: str, expected: list[str]) -> None:
    assert [t.name for t in parse_failed_tests(log)] == expected


def test_junit_reports_are_parsed() -> None:
    xml = """<?xml version="1.0"?><testsuites><testsuite name="s">
      <testcase classname="tests.test_core" name="test_add"><failure message="boom"/></testcase>
      <testcase classname="tests.test_core" name="test_sub"/>
      <testcase classname="tests.test_core" name="test_skip"><skipped/></testcase>
    </testsuite></testsuites>"""
    assert [(t.name, t.outcome) for t in parse_junit(xml)] == [
        ("tests.test_core::test_add", "failed"),
        ("tests.test_core::test_sub", "passed"),
        ("tests.test_core::test_skip", "skipped"),
    ]
    assert parse_junit("<not xml") == []
    bomb = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><testsuite><testcase name="&a;"/></testsuite>'
    assert parse_junit(bomb) == []  # entity declarations are refused (defusedxml)


def test_github_fetches_junit_artifacts() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("junit.xml", "<testsuite><testcase name='t'><failure/></testcase></testsuite>")
        zf.writestr("coverage.xml", "<coverage/>")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/artifacts"):
            artifacts = [
                {"id": 1, "name": "test-results", "size_in_bytes": 300, "expired": False},
                {"id": 2, "name": "dist", "size_in_bytes": 300, "expired": False},
            ]
            return httpx.Response(200, json={"artifacts": artifacts})
        assert request.url.path.endswith("/artifacts/1/zip")
        return httpx.Response(200, content=buf.getvalue())

    reports = GitHubClient(transport=httpx.MockTransport(handler)).get_test_reports(REPO, 7)
    assert [name for name, _ in reports] == ["test-results"]


# --- flaky tests -----------------------------------------------------------------------------------


def test_failing_tests_are_recorded_at_ingest(session_factory: sessionmaker[Session]) -> None:
    gh = _gh()
    gh.test_reports[1] = [
        ("junit", "<testsuite><testcase classname='e2e' name='login'><error/></testcase></testsuite>")
    ]
    _ingest(session_factory, gh)
    with session_factory() as s:
        names = sorted(t.test_name for t in s.scalars(select(TestResult)))
    assert names == ["e2e::login", "tests/test_core.py::test_add"]


def test_a_green_rerun_of_the_same_commit_marks_tests_flaky(session_factory: sessionmaker[Session]) -> None:
    gh = _gh()
    incident_id = _ingest(session_factory, gh)

    with session_factory() as s:
        repo = s.scalar(select(Repository))
        assert repo is not None
        affected = record_green_run(s, repo, replace(gh.runs[1], run_attempt=2, conclusion="success"))
        s.commit()
        (flaky,) = flaky_tests(s)

    assert affected == [incident_id]
    assert flaky.test_name == "tests/test_core.py::test_add" and flaky.flips == 1 and flaky.score == 1.0
    assert "pytest.mark.flaky" in flaky.quarantine
    with session_factory() as s:
        inc = s.get(Incident, incident_id)
        assert inc is not None and inc.status == IncidentStatus.RESOLVED
        assert inc.outcome == Outcome.PASSED_ON_RERUN and inc.category == "flaky_test" and inc.resolved_at


def test_green_run_of_another_commit_is_not_a_flake(session_factory: sessionmaker[Session]) -> None:
    gh = _gh()
    _ingest(session_factory, gh)
    with session_factory() as s:
        repo = s.scalar(select(Repository))
        assert repo is not None
        assert record_green_run(s, repo, replace(gh.runs[1], run_id=2, commit_sha="def", conclusion="success")) == []
        s.commit()
        assert flaky_tests(s) == []


def test_the_agent_is_told_about_known_flaky_tests(session_factory: sessionmaker[Session]) -> None:
    gh = _gh()
    first = _ingest(session_factory, gh)
    with session_factory() as s:
        repo = s.scalar(select(Repository))
        assert repo is not None
        record_green_run(s, repo, replace(gh.runs[1], run_attempt=2, conclusion="success"))
        s.commit()
    assert first
    gh.add_failed_run(3, LOG, sha="def")  # the same test fails again on a new commit
    incident_id = _ingest(session_factory, gh, 3)
    llm = ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH])

    run_analysis(session_factory, incident_id, gh, llm)

    assert "PASSED on a re-run of the same commit" in llm.prompts[0] and "test_add" in llm.prompts[0]


def test_green_run_webhook_is_recorded(session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch) -> None:
    import workers.tasks

    gh = _gh()
    _ingest(session_factory, gh)
    monkeypatch.setattr(workers.tasks, "get_sessionmaker", lambda: session_factory)
    monkeypatch.setattr(workers.tasks, "publish", lambda *a, **k: None)
    payload = {
        "id": 1, "run_attempt": 2, "name": "CI", "head_sha": "abc", "head_branch": "main", "status": "completed",
        "conclusion": "success", "html_url": "https://github.com/octo/app/actions/runs/1",
        "path": ".github/workflows/ci.yml",
    }  # fmt: skip
    assert workers.tasks._is_green({"action": "completed", "workflow_run": payload})
    assert workers.tasks.record_green_run_task("octo/app", payload) == 1
    assert workers.tasks.record_green_run_task("someone/else", payload) == 0  # not connected


# --- memory ------------------------------------------------------------------------------------------


def test_hashing_embedder_matches_the_same_error_despite_noise() -> None:
    e = HashingEmbedder()
    a, b, c = e.embed(
        [
            "ModuleNotFoundError: No module named 'requests' at line 12 (0.41s)",
            "ModuleNotFoundError: No module named 'requests' at line 87 (1.02s)",
            "AssertionError: assert add(2, 3) == 6",
        ]
    )
    assert cosine(a, b) > 0.95 and cosine(a, c) < 0.3


def test_analysis_is_remembered_with_its_outcome(session_factory: sessionmaker[Session]) -> None:
    gh = _gh()
    incident_id = _ingest(session_factory, gh)
    saver = InMemorySaver()
    run_analysis(session_factory, incident_id, gh, ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH]), saver)

    with session_factory() as s:
        mem = s.scalar(select(IncidentMemory))
        assert mem is not None and mem.outcome == "proposed" and mem.embedding_model == "local-hash-v1"
        assert mem.files == ["tests/test_core.py"] and "test expectation is wrong" in (mem.root_cause or "")
        patch_id = s.scalars(select(Incident)).one().patches[0].id
        assert s.scalar(select(LLMUsage.tokens)) == 350  # 3 structured calls + 1 tool step in ScriptedLLM

    review = {"decision": "approve", "actor": "alice", "patch_id": str(patch_id), "patch_version": 1, "files": None}
    resume_analysis(session_factory, incident_id, gh, ScriptedLLM([]), review, saver)
    with session_factory() as s:
        mem = s.scalar(select(IncidentMemory))
        assert mem is not None and mem.outcome == "approved"


def _accepted_memory(session_factory: sessionmaker[Session], gh: FakeProvider, outcome: str = "merged") -> uuid.UUID:
    first = _ingest(session_factory, gh)
    run_analysis(session_factory, first, gh, ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH]))
    with session_factory() as s:
        memory.set_outcome(s, first, outcome)
        inc = s.get(Incident, first)
        assert inc is not None
        inc.status = IncidentStatus.RESOLVED  # so the next failure opens a new incident
        s.commit()
    return first


def test_accepted_fixes_become_examples_for_similar_failures(session_factory: sessionmaker[Session]) -> None:
    gh = _gh()
    _accepted_memory(session_factory, gh)
    gh.add_failed_run(2, LOG, sha="def")
    second = _ingest(session_factory, gh, 2)
    llm = ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH])

    run_analysis(session_factory, second, gh, llm)

    assert "Similar past incidents whose fix a human accepted" in llm.prompts[0]
    assert "+    assert add(2, 3) == 5" in llm.prompts[0]  # the accepted diff is shown


def test_rejected_fixes_are_not_examples(session_factory: sessionmaker[Session]) -> None:
    gh = _gh()
    _accepted_memory(session_factory, gh, outcome="rejected")
    gh.add_failed_run(2, LOG, sha="def")
    llm = ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH])
    run_analysis(session_factory, _ingest(session_factory, gh, 2), gh, llm)
    assert "Similar past incidents" not in llm.prompts[0]


def test_search_tool_lists_similar_incidents(session_factory: sessionmaker[Session]) -> None:
    gh = _gh()
    first = _accepted_memory(session_factory, gh)

    def search(query: str) -> str:
        with session_factory() as s:
            return memory.format_search(memory.search(s, HashingEmbedder(), query))

    tools = RepoTools(provider=gh, repo=REPO, ref="abc", similar=search)
    assert "search_similar_incidents" in {t.name for t in tools.as_langchain_tools()}
    out = tools.search_similar_incidents("assert 5 == 6 in test_add")
    assert "octo/app" in out and "fix merged" in out and "tests/test_core.py" in out
    assert first


def test_related_endpoint_lists_recurring_and_similar(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    gh = _gh()
    first = _accepted_memory(session_factory, gh)
    gh.add_failed_run(2, LOG, sha="def")
    second = _ingest(session_factory, gh, 2)

    body = client.get(f"/api/incidents/{second}/related").json()

    assert [r["id"] for r in body["recurring"]] == [str(first)]  # same fingerprint
    assert body["similar"] == []  # the only similar one is already listed as recurring


# --- repository settings ------------------------------------------------------------------------------


def test_skip_rules() -> None:
    s = RepoSettings(
        watched_branches=["main", "release/*"], ignored_workflows=["Docs*", ".github/workflows/nightly.yml"]
    )
    assert skip_reason(s, "main", "CI", None) is None
    assert skip_reason(s, "release/1.2", "CI", None) is None
    assert "not watched" in (skip_reason(s, "feature/x", "CI", None) or "")
    assert "ignored" in (skip_reason(s, "main", "Docs build", None) or "")
    assert "ignored" in (skip_reason(s, "main", "Nightly", ".github/workflows/nightly.yml") or "")
    assert risk_allowed(RepoSettings(max_risk="medium"), "low") and not risk_allowed(
        RepoSettings(max_risk="low"), "high"
    )


def test_unwatched_branches_are_not_ingested(session_factory: sessionmaker[Session]) -> None:
    gh = _gh()
    with session_factory() as s:
        s.add(Repository(provider="github", owner="octo", name="app", settings={"watched_branches": ["release/*"]}))
        s.commit()
        result = ingest_run(s, gh, REPO, 1)
    assert result.created == [] and "not watched" in (result.skipped or "")


def test_settings_api_round_trip(client: TestClient, session_factory: sessionmaker[Session]) -> None:
    _ingest(session_factory, _gh())
    repo = _repo(session_factory)
    body = {"watched_branches": ["main", " "], "ignored_workflows": [], "max_risk": "low", "daily_token_budget": 5000}

    saved = client.put(f"/api/repos/{repo.id}/settings", json=body).json()

    assert saved["settings"]["watched_branches"] == ["main"] and saved["tokens_today"] == 0
    assert client.get(f"/api/repos/{repo.id}/settings").json()["settings"]["max_risk"] == "low"
    assert client.put(f"/api/repos/{repo.id}/settings", json={**body, "max_risk": "extreme"}).status_code == 422


def test_risk_policy_blocks_approval(client: TestClient, session_factory: sessionmaker[Session]) -> None:
    gh = _gh()
    incident_id = _ingest(session_factory, gh)
    with session_factory() as s:
        repo = s.scalar(select(Repository))
        assert repo is not None
        repo.settings = {"max_risk": "low"}
        s.commit()
    medium = GOOD_PATCH.model_copy(update={"risk_level": "medium"})
    run_analysis(session_factory, incident_id, gh, ScriptedLLM([CODE_BUG, DIAGNOSIS, medium]))

    detail = client.get(f"/api/incidents/{incident_id}").json()
    patch = detail["patches"][0]
    assert "only allows low-risk" in patch["rationale"]["policy"]
    r = client.post(f"/api/incidents/{incident_id}/review", json={"decision": "approve", "patch_id": patch["id"]})
    assert r.status_code == 409 and "risk policy" in r.json()["detail"]


def test_daily_budget_stops_analysis(client: TestClient, session_factory: sessionmaker[Session]) -> None:
    from app.api.incidents import get_analysis_enqueuer

    client.app.dependency_overrides[get_analysis_enqueuer] = lambda: lambda i: None  # type: ignore[attr-defined]
    incident_id = _ingest(session_factory, _gh())
    with session_factory() as s:
        repo = s.scalar(select(Repository))
        assert repo is not None
        repo.settings = {"daily_token_budget": 1000}
        s.add(LLMUsage(repository_id=repo.id, kind="analyze", tokens=1200))
        s.commit()
        assert budget_exceeded(s, repo)

    import app.api.incidents

    app.api.incidents.llm_configured = lambda: True  # type: ignore[assignment]
    try:
        r = client.post(f"/api/incidents/{incident_id}/analyze")
    finally:
        from app.llm import llm_configured

        app.api.incidents.llm_configured = llm_configured
    assert r.status_code == 429 and "daily LLM budget" in r.json()["detail"]


# --- metrics --------------------------------------------------------------------------------------------


def test_metrics(client: TestClient, session_factory: sessionmaker[Session]) -> None:
    gh = _gh()
    incident_id = _ingest(session_factory, gh)
    run_analysis(session_factory, incident_id, gh, ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH]))
    with session_factory() as s:
        repo = s.scalar(select(Repository))
        assert repo is not None
        record_green_run(s, repo, replace(gh.runs[1], run_id=5, commit_sha="zzz", conclusion="success"))
        inc = s.get(Incident, incident_id)
        assert inc is not None
        inc.created_at = datetime.now(UTC) - timedelta(hours=3)
        memory.close_incident(s, inc, Outcome.FIXED_BY_PR)
        s.commit()

    m = client.get("/api/metrics?days=7").json()

    assert m["runs"] == {"total": 2, "failed": 1, "failure_rate": 0.5}
    assert m["incidents"]["by_category"] == {"code_bug": 1} and m["incidents"]["by_outcome"] == {"fixed_by_pr": 1}
    assert 2.9 < m["mttr_hours"]["median"] < 3.1
    assert m["validation"]["not_validated"] == 1 and m["tokens"]["total"] == 350
    assert len(m["daily"]) == 8 and sum(d["failures"] for d in m["daily"]) == 1
    assert client.get("/api/flaky-tests").json() == []
