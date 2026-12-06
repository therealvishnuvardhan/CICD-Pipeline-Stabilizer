"""Phase 3: human review, regenerate with feedback, opening the pull request, and tracking it."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Approval, AuditLog, Incident, IncidentStatus, PatchProposal, PatchStatus, PullRequest
from app.providers.base import RepoRef
from app.services.analysis import resume_analysis, run_analysis
from app.services.pr_status import aggregate_checks, refresh_pull_request
from tests.fakes import FakeProvider
from tests.test_agent import CODE_BUG, DIAGNOSIS, GOOD_PATCH, TEST_FILE, ScriptedLLM, patches

FIXED = TEST_FILE.replace("== 6", "== 5")


@pytest.fixture
def saver() -> InMemorySaver:
    return InMemorySaver()  # shared by run and resume, like Postgres across worker processes


@pytest.fixture
def paused(session_factory: sessionmaker[Session], saver: InMemorySaver) -> tuple[FakeProvider, uuid.UUID]:
    """An incident whose analysis produced a patch and is waiting for review."""
    from tests.test_agent import CASES, RepoRef, ingest_run

    gh = FakeProvider(files={"tests/test_core.py": TEST_FILE})
    gh.add_failed_run(1, CASES[0].log)
    with session_factory() as s:
        incident_id = ingest_run(s, gh, RepoRef("github", "octo", "app"), 1).created[0]
    incident = run_analysis(session_factory, incident_id, gh, ScriptedLLM([CODE_BUG, DIAGNOSIS, GOOD_PATCH]), saver)
    assert incident.status == IncidentStatus.AWAITING_REVIEW
    assert incident.analysis is not None and incident.analysis["awaiting_review"] is True
    return gh, incident_id


def _patch(session_factory: sessionmaker[Session], incident_id: uuid.UUID, version: int = 1) -> PatchProposal:
    return next(p for p in patches(session_factory, incident_id) if p.version == version)


def _approve(patch: PatchProposal, files: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "decision": "approve",
        "actor": "alice",
        "patch_id": str(patch.id),
        "patch_version": patch.version,
        "files": files,
    }


def test_patch_stores_full_contents_for_the_editor(session_factory: sessionmaker[Session], paused: Any) -> None:
    _, incident_id = paused
    patch = _patch(session_factory, incident_id)
    assert patch.status == PatchStatus.PROPOSED
    assert patch.files == [{"path": "tests/test_core.py", "original": TEST_FILE, "updated": FIXED}]


def test_approve_opens_a_pull_request(
    session_factory: sessionmaker[Session], saver: InMemorySaver, paused: Any
) -> None:
    gh, incident_id = paused
    patch = _patch(session_factory, incident_id)

    incident = resume_analysis(session_factory, incident_id, gh, ScriptedLLM([]), _approve(patch), saver)

    assert incident.status == IncidentStatus.PR_OPEN
    # one commit on top of the target branch head, on the tool's own branch
    [(sha, commit)] = gh.commits.items()
    assert commit["parent"] == "head-main" and commit["files"] == {"tests/test_core.py": FIXED}
    branch = f"stabilizer/fix-{str(incident_id)[:8]}-v1"
    assert gh.branches == {branch: sha}
    pr = gh.pulls[1]
    assert pr["base"]["ref"] == "main" and pr["head"]["ref"] == branch
    assert pr["title"].endswith("[CI Stabilizer]") and pr["labels"] == ["ci-stabilizer"]
    assert DIAGNOSIS.root_cause in pr["body"] and "@alice" in pr["body"] and "tests/test_core.py" in pr["body"]
    with session_factory() as s:
        [row] = s.scalars(select(PullRequest)).all()
        assert row.provider_pr_number == 1 and row.branch == branch and row.head_sha == sha
        assert s.get(PatchProposal, patch.id).status == PatchStatus.APPROVED  # type: ignore[union-attr]
        assert s.scalar(select(AuditLog).where(AuditLog.action == "pr.opened")) is not None


def test_approve_with_reviewer_edits_commits_the_edits(
    session_factory: sessionmaker[Session], saver: InMemorySaver, paused: Any
) -> None:
    gh, incident_id = paused
    edited = FIXED.replace("def test_add():", "def test_add():\n    # 2 + 3 is 5")
    patch = _patch(session_factory, incident_id)

    resume_analysis(
        session_factory, incident_id, gh, ScriptedLLM([]), _approve(patch, {"tests/test_core.py": edited}), saver
    )

    [commit] = gh.commits.values()
    assert commit["files"] == {"tests/test_core.py": edited}


def test_conflict_keeps_the_incident_reviewable_and_retry_works(
    session_factory: sessionmaker[Session], saver: InMemorySaver, paused: Any
) -> None:
    gh, incident_id = paused
    patch = _patch(session_factory, incident_id)
    gh.ref_files["head-main"] = {"tests/test_core.py": TEST_FILE + "\n# someone else changed this\n"}

    incident = resume_analysis(session_factory, incident_id, gh, ScriptedLLM([]), _approve(patch), saver)

    assert incident.status == IncidentStatus.AWAITING_REVIEW
    assert incident.analysis is not None and "has changed tests/test_core.py" in incident.analysis["pr_error"]
    assert gh.commits == {} and gh.pulls == {}

    del gh.ref_files["head-main"]  # the other change was reverted; approving again succeeds
    incident = resume_analysis(session_factory, incident_id, gh, ScriptedLLM([]), _approve(patch), saver)
    assert incident.status == IncidentStatus.PR_OPEN and len(gh.pulls) == 1


def test_regenerate_uses_feedback_and_supersedes_the_old_version(
    session_factory: sessionmaker[Session], saver: InMemorySaver, paused: Any
) -> None:
    gh, incident_id = paused
    llm = ScriptedLLM([GOOD_PATCH])
    review = {"decision": "regenerate", "actor": "alice", "feedback": "Also add a comment explaining the value"}

    incident = resume_analysis(session_factory, incident_id, gh, llm, review, saver)

    assert incident.status == IncidentStatus.AWAITING_REVIEW
    assert "Also add a comment" in llm.prompts[-1] and "-    assert add(2, 3) == 6" in llm.prompts[-1]
    v1, v2 = _patch(session_factory, incident_id, 1), _patch(session_factory, incident_id, 2)
    assert v1.status == PatchStatus.SUPERSEDED and v2.status == PatchStatus.PROPOSED
    assert v2.rationale["feedback"] == review["feedback"]
    # The regenerated version can then be approved from the same thread.
    incident = resume_analysis(session_factory, incident_id, gh, ScriptedLLM([]), _approve(v2), saver)
    assert incident.status == IncidentStatus.PR_OPEN
    assert next(iter(gh.branches)).endswith("-v2")


# --- API -----------------------------------------------------------------------------------------


@pytest.fixture
def resumed(client: TestClient) -> list[tuple[str, dict[str, Any]]]:
    from app.api.reviews import get_resume_enqueuer

    calls: list[tuple[str, dict[str, Any]]] = []
    client.app.dependency_overrides[get_resume_enqueuer] = lambda: lambda i, r: calls.append((i, r))  # type: ignore[attr-defined]
    return calls


def test_api_approve_queues_the_pr(
    client: TestClient, session_factory: sessionmaker[Session], paused: Any, resumed: list[Any]
) -> None:
    _, incident_id = paused
    patch = _patch(session_factory, incident_id)

    res = client.post(f"/api/incidents/{incident_id}/review", json={"decision": "approve", "patch_id": str(patch.id)})

    assert res.status_code == 202
    [(queued_id, review)] = resumed
    assert queued_id == str(incident_id) and review["patch_version"] == 1 and review["actor"] == "local-user"
    assert review["files"] is None
    detail = client.get(f"/api/incidents/{incident_id}").json()
    assert detail["status"] == "approved"
    assert detail["approvals"][0]["decision"] == "approve"
    assert detail["patches"][0]["files"][0]["path"] == "tests/test_core.py"
    # a second approval while the first is running is refused
    again = client.post(f"/api/incidents/{incident_id}/review", json={"decision": "approve"})
    assert again.status_code == 409


def test_api_approve_with_edits_checks_policy(
    client: TestClient, session_factory: sessionmaker[Session], paused: Any, resumed: list[Any]
) -> None:
    _, incident_id = paused
    url = f"/api/incidents/{incident_id}/review"

    other_file = client.post(url, json={"decision": "approve", "files": {".env": "SECRET=1"}})
    assert other_file.status_code == 422 and "Only the patched files" in other_file.json()["detail"]
    too_big = client.post(url, json={"decision": "approve", "files": {"tests/test_core.py": "x\n" * 500}})
    assert too_big.status_code == 422 and "limit" in too_big.json()["detail"]
    assert resumed == []

    edited = FIXED + "\n# reviewed\n"
    ok = client.post(url, json={"decision": "approve", "files": {"tests/test_core.py": edited}})
    assert ok.status_code == 202 and resumed[0][1]["files"] == {"tests/test_core.py": edited}
    with session_factory() as s:
        approval = s.scalars(select(Approval)).one()
        assert approval.edited_diff and "+# reviewed" in approval.edited_diff


def test_api_reject_and_stale_patch(
    client: TestClient, session_factory: sessionmaker[Session], paused: Any, resumed: list[Any]
) -> None:
    _, incident_id = paused
    url = f"/api/incidents/{incident_id}/review"

    stale = client.post(url, json={"decision": "approve", "patch_id": str(uuid.uuid4())})
    assert stale.status_code == 409 and "newer patch" in stale.json()["detail"]

    res = client.post(url, json={"decision": "reject", "feedback": "Wrong approach"})
    assert res.status_code == 202 and res.json() == {"status": "rejected"}
    assert resumed == []
    with session_factory() as s:
        incident = s.get(Incident, incident_id)
        assert incident is not None and incident.status == IncidentStatus.REJECTED
        assert _patch(session_factory, incident_id).status == PatchStatus.REJECTED
    audit = client.get("/api/audit", params={"target": str(incident_id)}).json()
    assert audit[0]["action"] == "patch.reject" and audit[0]["actor"] == "local-user"


def test_api_regenerate_needs_an_llm(client: TestClient, paused: Any, resumed: list[Any]) -> None:
    _, incident_id = paused
    res = client.post(f"/api/incidents/{incident_id}/review", json={"decision": "regenerate", "feedback": "x"})
    assert res.status_code == 503


def test_api_rerun_and_resolve(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, paused: Any, session_factory: sessionmaker[Session]
) -> None:
    gh, incident_id = paused
    import app.api.reviews

    monkeypatch.setattr(app.api.reviews, "get_provider", lambda *_: gh)
    assert client.post(f"/api/incidents/{incident_id}/rerun").status_code == 200
    assert gh.reruns == [1]
    assert client.post(f"/api/incidents/{incident_id}/resolve").json() == {"status": "resolved"}


# --- PR tracking ---------------------------------------------------------------------------------


def test_aggregate_checks() -> None:
    done = {"status": "completed"}
    assert aggregate_checks([]) == "pending"
    assert aggregate_checks([{**done, "conclusion": "success"}, {**done, "conclusion": "skipped"}]) == "success"
    assert aggregate_checks([{**done, "conclusion": "success"}, {"status": "in_progress", "conclusion": None}]) == (
        "pending"
    )
    assert aggregate_checks([{"status": "in_progress"}, {**done, "conclusion": "failure"}]) == "failure"


def test_pr_ci_and_merge_are_tracked(session_factory: sessionmaker[Session], saver: InMemorySaver, paused: Any) -> None:
    gh, incident_id = paused
    resume_analysis(
        session_factory, incident_id, gh, ScriptedLLM([]), _approve(_patch(session_factory, incident_id)), saver
    )
    sha = next(iter(gh.commits))
    gh.check_runs[sha] = [{"name": "CI", "status": "completed", "conclusion": "success"}]

    with session_factory() as s:
        pr = s.scalars(select(PullRequest)).one()
        assert refresh_pull_request(s, gh, pr) is True
        assert pr.ci_status == "success" and pr.checks == {"CI": "success"}
        assert refresh_pull_request(s, gh, pr) is False  # nothing changed: no writes, no events

        gh.pulls[1].update({"state": "closed", "merged": True})
        assert refresh_pull_request(s, gh, pr) is True
        incident = s.get(Incident, incident_id)
        assert pr.state == "merged" and pr.closed_at is not None
        assert incident is not None and incident.status == IncidentStatus.RESOLVED


def test_fix_branch_activity_is_not_a_new_incident() -> None:
    from workers.tasks import _fix_branch_of

    assert _fix_branch_of("workflow_run", {"workflow_run": {"head_branch": "stabilizer/fix-abc-v1"}}) == (
        "stabilizer/fix-abc-v1"
    )
    assert _fix_branch_of("workflow_run", {"workflow_run": {"head_branch": "main"}}) is None
    assert _fix_branch_of("pull_request", {"pull_request": {"head": {"ref": "stabilizer/fix-abc-v2"}}}) is not None


# --- sign-in -------------------------------------------------------------------------------------


@pytest.fixture
def oauth(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings

    monkeypatch.setenv("GITHUB_OAUTH_CLIENT_ID", "cid")
    monkeypatch.setenv("GITHUB_OAUTH_CLIENT_SECRET", "csecret")
    monkeypatch.setenv("SESSION_SECRET", "a-long-enough-session-secret")
    monkeypatch.setenv("ALLOWED_GITHUB_USERS", '["alice"]')
    get_settings.cache_clear()


def test_signed_sessions(oauth: None) -> None:
    import time

    from app.auth import sign, unsign

    token = sign({"login": "alice", "exp": time.time() + 60})
    assert unsign(token) == {"login": "alice", "exp": pytest.approx(time.time() + 60, abs=5)}
    body, mac = token.rsplit(".", 1)
    assert unsign(body + "." + "0" * len(mac)) is None
    assert unsign(sign({"login": "alice", "exp": time.time() - 1})) is None


def test_actions_require_an_allowed_user_when_sign_in_is_on(
    oauth: None, client: TestClient, paused: Any, resumed: list[Any]
) -> None:
    import time

    from app.auth import COOKIE, sign

    _, incident_id = paused
    url = f"/api/incidents/{incident_id}/review"
    assert client.get("/auth/me").json() == {"auth_enabled": True, "user": None}
    assert client.post(url, json={"decision": "reject"}).status_code == 401
    assert client.post("/api/repos", json={"repo": "octo/other"}).status_code == 401
    assert client.get(f"/api/incidents/{incident_id}").status_code == 401  # private code and logs
    assert client.get("/health").status_code == 200

    client.cookies.set(COOKIE, sign({"login": "mallory", "exp": time.time() + 60}))
    assert client.post(url, json={"decision": "reject"}).status_code == 401  # signed in but not allowed

    client.cookies.set(COOKIE, sign({"login": "Alice", "exp": time.time() + 60}))
    assert client.get("/auth/me").json()["user"] == "Alice"
    assert client.get(f"/api/incidents/{incident_id}").status_code == 200
    assert client.post(url, json={"decision": "reject"}).status_code == 202


def test_settings_never_leak_secrets(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings

    monkeypatch.setenv("GEMINI_API_KEY", "AIza-very-secret")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_very_secret")
    get_settings.cache_clear()
    res = client.get("/api/settings")
    assert res.status_code == 200
    body = res.json()
    assert body["llm"]["configured"] is True and body["github"]["mode"] == "token"
    assert "secret" not in res.text.replace("webhook_secret_set", "")


def test_regenerate_is_refused_after_a_recommendation(
    client: TestClient, session_factory: sessionmaker[Session], resumed: list[Any]
) -> None:
    from app.agent.schemas import Classification, Recommendation
    from tests.test_agent import CASES, RepoRef, ingest_run

    gh = FakeProvider()
    gh.add_failed_run(2, CASES[0].log)
    with session_factory() as s:
        incident_id = ingest_run(s, gh, RepoRef("github", "octo", "app"), 2).created[0]
    infra = Classification(category="infra", confidence=0.8, summary="runner died", needs_code_change=False)
    advice = Recommendation(root_cause="The runner ran out of disk.", evidence=[], suggested_action="Re-run.")
    incident = run_analysis(session_factory, incident_id, gh, ScriptedLLM([infra, advice]), InMemorySaver())
    assert incident.analysis is not None and incident.analysis["awaiting_review"] is False

    res = client.post(f"/api/incidents/{incident_id}/review", json={"decision": "regenerate", "feedback": "x"})
    assert res.status_code == 409 and "re-analyse" in res.json()["detail"]


def test_merged_incident_cannot_be_reanalysed_and_fix_is_not_applied_twice(
    client: TestClient,
    session_factory: sessionmaker[Session],
    saver: InMemorySaver,
    paused: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.pull_requests import PRConflictError, open_pull_request

    gh, incident_id = paused
    patch = _patch(session_factory, incident_id)
    resume_analysis(session_factory, incident_id, gh, ScriptedLLM([]), _approve(patch), saver)
    gh.pulls[1].update({"state": "closed", "merged": True})
    with session_factory() as s:
        refresh_pull_request(s, gh, s.scalars(select(PullRequest)).one())

    monkeypatch.setattr("app.api.incidents.llm_configured", lambda: True)
    res = client.post(f"/api/incidents/{incident_id}/analyze")
    assert res.status_code == 409 and "#1" in res.json()["detail"] and "merged" in res.json()["detail"]

    # Even if asked directly, a patch whose result is already on the branch is refused.
    gh.ref_files["head-main"] = {"tests/test_core.py": FIXED}
    with pytest.raises(PRConflictError, match="already contains this fix"):
        open_pull_request(gh, RepoRef("github", "octo", "app"), "main", "stabilizer/x", patch.files, "t", "b")


def test_tracing_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    from app.config import get_settings
    from app.tracing import configure_tracing, run_config, tracing_enabled

    configure_tracing()
    assert not tracing_enabled() and os.environ["LANGSMITH_TRACING"] == "false"

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_test")
    get_settings.cache_clear()
    configure_tracing()
    assert tracing_enabled() and os.environ["LANGSMITH_PROJECT"] == "ci-stabilizer"
    config = run_config("t1", "i1", "octo/app", "analyze")
    assert config["metadata"] == {"incident_id": "i1", "repo": "octo/app", "thread_id": "t1"}
    assert config["configurable"] == {"thread_id": "t1"}


def test_failed_sign_in_returns_to_the_login_page(oauth: None, client: TestClient) -> None:
    res = client.get("/auth/callback", params={"code": "x", "state": "forged"}, follow_redirects=False)
    assert res.status_code == 307 and res.headers["location"].startswith("http://localhost:3000/login?error=")
    cancelled = client.get("/auth/callback", params={"error": "access_denied"}, follow_redirects=False)
    assert "cancelled" in cancelled.headers["location"]
