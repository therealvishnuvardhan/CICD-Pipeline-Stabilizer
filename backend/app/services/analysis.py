"""Run the agent on an incident and store its diagnosis and patch."""

import contextlib
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.graph import AgentDeps, AgentState, build_graph
from app.agent.prompts import PROMPT_VERSION
from app.agent.tools import RepoTools
from app.config import get_settings
from app.db.models import AuditLog, FailureEvent, Incident, IncidentStatus, PatchProposal
from app.events import publish
from app.llm.runtime import AgentLLM
from app.log import get_logger
from app.providers.base import Provider, RepoRef
from app.triage import excerpt_to_text

log = get_logger(__name__)

MAX_DIFF_CHARS = 12_000
MAX_WORKFLOW_CHARS = 8_000


class AnalysisError(RuntimeError):
    pass


@contextlib.contextmanager
def checkpointer() -> Iterator[BaseCheckpointSaver[Any]]:
    """Postgres checkpoints in deployment (graph runs survive restarts; Phase 3 resumes them), memory in tests."""
    url = get_settings().database_url
    if url.startswith("postgresql"):
        from langgraph.checkpoint.postgres import PostgresSaver

        with PostgresSaver.from_conn_string(url.replace("+psycopg", "")) as saver:
            saver.setup()
            yield saver
    else:
        yield InMemorySaver()


def _clip(text: str | None, limit: int) -> str | None:
    if not text:
        return text
    return text if len(text) <= limit else text[:limit] + "\n... [truncated]"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def run_analysis(
    sessions: sessionmaker[Session],
    incident_id: uuid.UUID,
    provider: Provider,
    llm: AgentLLM,
) -> Incident:
    with sessions() as session:
        incident = session.get(Incident, incident_id)
        if incident is None:
            raise AnalysisError("Incident not found")
        failure = session.scalars(
            select(FailureEvent).where(FailureEvent.incident_id == incident_id).order_by(FailureEvent.created_at.desc())
        ).first()
        if failure is None:
            raise AnalysisError("Incident has no recorded failure")
        run, repo = failure.run, incident.repository
        ref = RepoRef(repo.provider, repo.owner, repo.name)
        thread_id = f"{incident_id}:{uuid.uuid4().hex[:8]}"
        incident.status = IncidentStatus.ANALYZING
        incident.analysis = {"steps": [], "started_at": _now()}
        incident.thread_id = thread_id
        session.commit()
        initial: AgentState = {
            "incident_id": str(incident_id),
            "repo": ref.full_name,
            "commit_sha": run.commit_sha,
            "branch": run.branch,
            "workflow_name": run.workflow_name,
            "workflow_path": run.workflow_path,
            "job_name": failure.job_name,
            "step_name": failure.step_name,
            "primary_error": failure.primary_error,
            "category_hint": failure.category_hint,
            "log_excerpt": excerpt_to_text(failure.excerpt),
            "attempts": 0,
        }
        log_path = failure.log_path
    publish("incident.updated", incident_id=incident_id)

    steps: list[dict[str, str]] = []

    def report(node: str, message: str) -> None:
        steps.append({"node": node, "message": message[:500], "at": _now()})
        with sessions() as s:
            inc = s.get(Incident, incident_id)
            if inc is not None:
                inc.analysis = {**(inc.analysis or {}), "steps": list(steps)}
                s.commit()
        publish("incident.progress", incident_id=incident_id, node=node, message=message[:500])

    try:
        report("fetch_context", "Loading the workflow file and the failing commit")
        if run.workflow_path:
            with contextlib.suppress(Exception):
                initial["workflow_file"] = _clip(
                    provider.read_file(ref, run.workflow_path, run.commit_sha), MAX_WORKFLOW_CHARS
                )
        with contextlib.suppress(Exception):
            initial["commit_diff"] = _clip(provider.get_commit_diff(ref, run.commit_sha), MAX_DIFF_CHARS)
        base_ref = None
        if run.workflow_path and run.branch:
            with contextlib.suppress(Exception):
                green = provider.get_last_green_run(ref, run.workflow_path, run.branch)
                if green and green.commit_sha != run.commit_sha:
                    base_ref = green.commit_sha

        tools = RepoTools(provider=provider, repo=ref, ref=run.commit_sha, log_path=log_path, base_ref=base_ref)
        graph = build_graph(AgentDeps(llm=llm, tools=tools, report=report))
        with checkpointer() as saver:
            final: AgentState = graph.compile(checkpointer=saver).invoke(
                initial, {"configurable": {"thread_id": thread_id}, "recursion_limit": 25}
            )
    except Exception as exc:
        log.exception("analysis.failed", incident_id=str(incident_id))
        with sessions() as s:
            inc = s.get(Incident, incident_id)
            assert inc is not None
            inc.status = IncidentStatus.FAILED
            inc.analysis = {**(inc.analysis or {}), "steps": steps, "error": f"{type(exc).__name__}: {exc}"[:800]}
            s.commit()
            s.refresh(inc)
        publish("incident.updated", incident_id=incident_id)
        return inc

    return _save_result(sessions, incident_id, final, steps, llm)


def _save_result(
    sessions: sessionmaker[Session],
    incident_id: uuid.UUID,
    final: AgentState,
    steps: list[dict[str, str]],
    llm: AgentLLM,
) -> Incident:
    c = final["classification"]
    detail = final.get("diagnosis") or final.get("recommendation") or {}
    patch = final.get("patch")
    models = sorted(llm.model_names)
    with sessions() as session:
        incident = session.get(Incident, incident_id)
        assert incident is not None
        incident.category = c["category"]
        incident.confidence = c["confidence"]
        incident.root_cause = detail.get("root_cause")
        incident.status = IncidentStatus.AWAITING_REVIEW
        incident.analysis = {
            "category": c["category"],
            "confidence": c["confidence"],
            "summary": c["summary"],
            "needs_code_change": c["needs_code_change"],
            "root_cause": detail.get("root_cause"),
            "evidence": detail.get("evidence", []),
            "suggested_action": detail.get("suggested_action"),
            "fix_strategy": detail.get("fix_strategy"),
            "files_to_change": detail.get("files_to_change", []),
            "tool_calls": final.get("tool_calls", []),
            "patch_attempts": final.get("attempts", 0),
            "patch_error": final.get("patch_error"),
            "steps": steps,
            "model": ", ".join(models),
            "tokens_used": llm.tokens_used,
            "prompt_version": PROMPT_VERSION,
            "finished_at": _now(),
        }
        if patch:
            version = (
                session.scalar(select(func.max(PatchProposal.version)).where(PatchProposal.incident_id == incident_id))
                or 0
            ) + 1
            session.add(
                PatchProposal(
                    incident_id=incident_id,
                    version=version,
                    diff=patch["diff"],
                    rationale={
                        "explanation": patch["explanation"],
                        "test_plan": patch["test_plan"],
                        "notes": patch["notes"],
                        "fix_strategy": detail.get("fix_strategy"),
                    },
                    risk_level=patch["risk_level"],
                    files_changed=patch["files_changed"],
                    validation_status="applies",  # sandbox verification arrives in Phase 4
                    model=", ".join(models),
                    prompt_version=PROMPT_VERSION,
                    tokens_used=llm.tokens_used,
                )
            )
        session.add(
            AuditLog(
                actor="agent",
                action="incident.analyzed",
                target=str(incident_id),
                details={"category": c["category"], "patch": bool(patch), "tokens": llm.tokens_used},
            )
        )
        session.commit()
        session.refresh(incident)
    publish("incident.updated", incident_id=incident_id)
    log.info("analysis.done", incident_id=str(incident_id), category=c["category"], patch=bool(patch))
    return incident
