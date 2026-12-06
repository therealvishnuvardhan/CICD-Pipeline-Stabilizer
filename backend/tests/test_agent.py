"""The agent graph end to end, with a scripted LLM and an in-memory repository."""

import uuid
from collections.abc import Sequence
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.patching import PatchError, apply_edits
from app.agent.schemas import Classification, Diagnosis, FileEdit, PatchPlan, Recommendation
from app.db.models import Incident, IncidentStatus, PatchProposal
from app.providers.base import RepoRef
from app.services.analysis import run_analysis
from app.services.ingest import ingest_run
from tests.fakes import FakeProvider
from tests.fixtures.github_logs import CASES

TEST_FILE = """from calculator import add


def test_add():
    assert add(2, 3) == 6


def test_add_negative():
    assert add(-1, 1) == 0
"""


class ScriptedLLM:
    """Returns pre-written answers in order, and records what it was asked."""

    def __init__(self, structured: list[BaseModel | Exception], tool_steps: Sequence[AIMessage] = ()):
        self._structured = list(structured)
        self._tool_steps = list(tool_steps)
        self.prompts: list[str] = []
        self.tokens_used = 0
        self.model_names = {"fake-model"}

    def structured(self, schema: type[BaseModel], messages: Sequence[BaseMessage], tier: str = "fast") -> Any:
        self.prompts.append(str(messages[-1].content))
        self.tokens_used += 100
        answer = self._structured.pop(0)
        if isinstance(answer, Exception):
            raise answer
        assert isinstance(answer, schema), f"expected {schema.__name__}, script has {type(answer).__name__}"
        return answer

    def tool_step(self, messages: Sequence[BaseMessage], tools: Sequence[BaseTool], tier: str = "fast") -> AIMessage:
        self.tokens_used += 50
        return self._tool_steps.pop(0) if self._tool_steps else AIMessage(content="Done.")


CODE_BUG = Classification(category="code_bug", confidence=0.9, summary="test_add expects 6", needs_code_change=True)
DIAGNOSIS = Diagnosis(
    root_cause="test_add expects add(2, 3) to be 6, but 2 + 3 is 5. The test expectation is wrong.",
    evidence=["E       assert 5 == 6"],
    files_to_change=["tests/test_core.py"],
    fix_strategy="Change the expected value to 5.",
    suggested_action="Fix the expected value in test_add.",
)
GOOD_PATCH = PatchPlan(
    explanation="2 + 3 is 5, so the test should expect 5.",
    edits=[
        FileEdit(path="tests/test_core.py", search="    assert add(2, 3) == 6", replace="    assert add(2, 3) == 5")
    ],
    risk_level="low",
    test_plan="pytest -q",
)
BAD_PATCH = PatchPlan(
    explanation="wrong quote",
    edits=[FileEdit(path="tests/test_core.py", search="assert add(2,3)==6", replace="x")],
    risk_level="low",
    test_plan="pytest -q",
)
READ_TEST = AIMessage(
    content="", tool_calls=[{"name": "read_file", "args": {"path": "tests/test_core.py"}, "id": "c1"}]
)


@pytest.fixture
def setup(session_factory: sessionmaker[Session]) -> tuple[FakeProvider, uuid.UUID]:
    gh = FakeProvider(
        files={"tests/test_core.py": TEST_FILE, "calculator/core.py": "def add(a, b):\n    return a + b\n"}
    )
    gh.add_failed_run(1, CASES[0].log)
    with session_factory() as s:
        result = ingest_run(s, gh, RepoRef("github", "octo", "app"), 1)
    return gh, result.created[0]


def patches(session_factory: sessionmaker[Session], incident_id: uuid.UUID) -> list[PatchProposal]:
    with session_factory() as s:
        return list(s.scalars(select(PatchProposal).where(PatchProposal.incident_id == incident_id)).all())


def test_code_bug_gets_a_patch_that_applies(session_factory: sessionmaker[Session], setup: Any) -> None:
    gh, incident_id = setup
    llm = ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH], tool_steps=[READ_TEST])

    incident = run_analysis(session_factory, incident_id, gh, llm)

    assert incident.status == IncidentStatus.AWAITING_REVIEW
    assert incident.category == "code_bug" and incident.confidence == 0.9
    assert incident.root_cause == DIAGNOSIS.root_cause
    assert incident.analysis is not None
    assert incident.analysis["tool_calls"] == ["read_file tests/test_core.py"]
    nodes = [s["node"] for s in incident.analysis["steps"]]
    assert nodes[0] == "fetch_context" and "check_patch" in nodes
    [patch] = patches(session_factory, incident_id)
    assert "-    assert add(2, 3) == 6" in patch.diff and "+    assert add(2, 3) == 5" in patch.diff
    assert patch.files_changed == ["tests/test_core.py"]
    assert patch.validation_status == "applies" and patch.risk_level == "low"
    # The log excerpt reached the model.
    assert "assert 5 == 6" in llm.prompts[0]


def test_bad_patch_is_retried_with_the_error(session_factory: sessionmaker[Session], setup: Any) -> None:
    gh, incident_id = setup
    llm = ScriptedLLM([CODE_BUG, DIAGNOSIS, BAD_PATCH, GOOD_PATCH])

    incident = run_analysis(session_factory, incident_id, gh, llm)

    assert incident.analysis is not None and incident.analysis["patch_attempts"] == 2
    assert "was not found" in llm.prompts[-1]  # the retry prompt carries the apply error
    assert len(patches(session_factory, incident_id)) == 1


def test_gives_up_after_max_attempts(session_factory: sessionmaker[Session], setup: Any) -> None:
    gh, incident_id = setup
    llm = ScriptedLLM([CODE_BUG, DIAGNOSIS, BAD_PATCH, BAD_PATCH, BAD_PATCH])

    incident = run_analysis(session_factory, incident_id, gh, llm)

    assert incident.status == IncidentStatus.AWAITING_REVIEW  # diagnosis is still useful
    assert incident.analysis is not None and "was not found" in incident.analysis["patch_error"]
    assert patches(session_factory, incident_id) == []


def test_infra_failure_gets_a_recommendation_without_patch(session_factory: sessionmaker[Session], setup: Any) -> None:
    gh, incident_id = setup
    infra = Classification(category="infra", confidence=0.8, summary="Runner timed out", needs_code_change=False)
    rec = Recommendation(root_cause="The job hit the time limit.", evidence=["exceeded"], suggested_action="Re-run")
    llm = ScriptedLLM([infra, rec])

    incident = run_analysis(session_factory, incident_id, gh, llm)

    assert incident.category == "infra"
    assert incident.analysis is not None and incident.analysis["suggested_action"] == "Re-run"
    assert incident.analysis["tool_calls"] == []
    assert patches(session_factory, incident_id) == []


def test_llm_failure_marks_incident_failed(session_factory: sessionmaker[Session], setup: Any) -> None:
    gh, incident_id = setup
    llm = ScriptedLLM([RuntimeError("429 quota exceeded")])

    incident = run_analysis(session_factory, incident_id, gh, llm)

    assert incident.status == IncidentStatus.FAILED
    assert incident.analysis is not None and "429 quota exceeded" in incident.analysis["error"]


def test_reanalysis_creates_a_new_patch_version(session_factory: sessionmaker[Session], setup: Any) -> None:
    gh, incident_id = setup
    run_analysis(session_factory, incident_id, gh, ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH]))
    run_analysis(session_factory, incident_id, gh, ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH]))
    assert sorted(p.version for p in patches(session_factory, incident_id)) == [1, 2]


def test_progress_is_published(session_factory: sessionmaker[Session], setup: Any, events: list[Any]) -> None:
    gh, incident_id = setup
    run_analysis(session_factory, incident_id, gh, ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH]))
    assert any(e[0] == "incident.progress" for e in events)


# --- patch policy --------------------------------------------------------------------------------


def plan(*edits: tuple[str, str, str], risk: str = "low") -> PatchPlan:
    return PatchPlan(
        explanation="x",
        edits=[FileEdit(path=p, search=s, replace=r) for p, s, r in edits],
        risk_level=risk,  # type: ignore[arg-type]
        test_plan="x",
    )


def test_patch_rejects_secret_files() -> None:
    with pytest.raises(PatchError, match="not allowed"):
        apply_edits(plan((".env", "", "TOKEN=x")), {".env": None})


def test_patch_rejects_ambiguous_search() -> None:
    with pytest.raises(PatchError, match="2 times"):
        apply_edits(plan(("a.py", "x = 1", "x = 2")), {"a.py": "x = 1\nx = 1\n"})


def test_patch_rejects_path_traversal() -> None:
    with pytest.raises(PatchError, match="inside the repository"):
        apply_edits(plan(("../etc/passwd", "", "x")), {})


def test_patch_can_create_a_file() -> None:
    result = apply_edits(plan(("requirements-dev.txt", "", "pytest\n")), {"requirements-dev.txt": None})
    assert "+++ b/requirements-dev.txt" in result.diff and "+pytest" in result.diff


def test_workflow_edits_are_high_risk() -> None:
    wf = "steps:\n  - run: npm run tests\n"
    result = apply_edits(
        plan((".github/workflows/ci.yml", "npm run tests", "npm test")), {".github/workflows/ci.yml": wf}
    )
    assert result.risk_level == "high"


def test_patch_size_limit() -> None:
    big = "\n".join(f"line {i}" for i in range(500)) + "\n"
    with pytest.raises(PatchError, match="limit"):
        apply_edits(plan(("a.txt", big, big.upper())), {"a.txt": big}, max_changed_lines=200)


# --- API -----------------------------------------------------------------------------------------


def test_analyze_endpoint_requires_llm_key(client: TestClient, setup: Any) -> None:
    _, incident_id = setup
    res = client.post(f"/api/incidents/{incident_id}/analyze")
    assert res.status_code == 503


def test_analyze_endpoint_queues(
    client: TestClient, setup: Any, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.api.incidents as incidents_api

    _, incident_id = setup
    queued: list[str] = []
    monkeypatch.setattr(incidents_api, "llm_configured", lambda: True)
    client.app.dependency_overrides[incidents_api.get_analysis_enqueuer] = lambda: queued.append  # type: ignore[attr-defined]

    assert client.post(f"/api/incidents/{incident_id}/analyze").status_code == 202
    assert queued == [str(incident_id)]
    with session_factory() as s:
        incident = s.get(Incident, incident_id)
        assert incident is not None and incident.status == IncidentStatus.ANALYZING
    assert client.post(f"/api/incidents/{incident_id}/analyze").status_code == 409


def test_incident_detail_includes_analysis_and_patch(
    client: TestClient, setup: Any, session_factory: sessionmaker[Session]
) -> None:
    gh, incident_id = setup
    run_analysis(session_factory, incident_id, gh, ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH]))
    detail = client.get(f"/api/incidents/{incident_id}").json()
    assert detail["analysis"]["root_cause"] == DIAGNOSIS.root_cause
    assert detail["patches"][0]["validation_status"] == "applies"
