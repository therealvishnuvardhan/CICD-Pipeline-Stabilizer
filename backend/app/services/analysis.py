"""Run the agent on an incident and store its diagnosis and patch."""

import contextlib
import uuid
from collections.abc import Iterator
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.graph import AgentDeps, AgentState, build_graph
from app.agent.prompts import PROMPT_VERSION
from app.agent.tools import RepoTools
from app.config import get_settings
from app.db.models import (
    AuditLog,
    FailureEvent,
    Incident,
    IncidentStatus,
    LLMUsage,
    PatchProposal,
    PatchStatus,
    PullRequest,
)
from app.errors import describe_failure
from app.events import publish
from app.llm.embeddings import get_embedder
from app.llm.runtime import AgentLLM
from app.log import get_logger
from app.notify import notify
from app.providers.base import Provider, RepoRef
from app.sandbox import make_validator, patch_confidence
from app.services import memory
from app.services.flaky import known_flaky_text
from app.services.pull_requests import branch_name, open_pull_request, pr_body, pr_title
from app.services.repo_settings import risk_allowed, settings_of
from app.tracing import run_config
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


Saver = BaseCheckpointSaver[Any]


@contextlib.contextmanager
def _saver(saver: Saver | None) -> Iterator[Saver]:
    if saver is not None:  # tests share one in-memory saver between run and resume
        yield saver
    else:
        with checkpointer() as cp:
            yield cp


class _Progress:
    """Records agent steps on the incident (for the UI timeline) and publishes them live."""

    def __init__(self, sessions: sessionmaker[Session], incident_id: uuid.UUID, steps: list[dict[str, str]]):
        self.sessions, self.incident_id, self.steps = sessions, incident_id, steps

    def __call__(self, node: str, message: str) -> None:
        self.steps.append({"node": node, "message": message[:500], "at": _now()})
        with self.sessions() as s:
            inc = s.get(Incident, self.incident_id)
            if inc is not None:
                inc.analysis = {**(inc.analysis or {}), "steps": list(self.steps)}
                s.commit()
        publish("incident.progress", incident_id=self.incident_id, node=node, message=message[:500])


def _pr_opener(provider: Provider, ref: RepoRef) -> Any:
    def open_pr(state: dict[str, Any], files: list[dict[str, Any]], risk: str) -> dict[str, Any]:
        c, review = state["classification"], state["review"]
        opened = open_pull_request(
            provider,
            ref,
            base_branch=state["base_branch"],
            branch=branch_name(state["incident_id"], int(review["patch_version"])),
            files=files,
            title=pr_title(c["summary"], c["category"]),
            body=pr_body(state, files, str(review.get("actor", "unknown")), risk),
        )
        return asdict(opened)

    return open_pr


def _similar_search(sessions: sessionmaker[Session], exclude: uuid.UUID) -> Any:
    def search(query: str) -> str:
        with sessions() as s:
            return memory.format_search(memory.search(s, get_embedder(), query, limit=5, exclude=exclude))

    return search


def _past_fixes(session: Session, failure: FailureEvent, incident_id: uuid.UUID) -> str | None:
    """Accepted fixes of the most similar past incidents, as few-shot examples for the prompt."""
    settings = get_settings()
    text = memory.memory_text(failure.primary_error, failure.error_signature)
    found = memory.search(
        session, get_embedder(), text, limit=settings.memory_examples, outcomes=memory.ACCEPTED, exclude=incident_id
    )
    good = [s for s in found if s.score >= settings.memory_min_similarity]
    return memory.format_examples(good) if good else None


def _record_usage(sessions: sessionmaker[Session], incident_id: uuid.UUID, llm: AgentLLM, kind: str) -> None:
    if not llm.tokens_used:
        return
    with sessions() as s:
        inc = s.get(Incident, incident_id)
        if inc is None:
            return
        s.add(
            LLMUsage(
                repository_id=inc.repository_id,
                incident_id=incident_id,
                kind=kind,
                model=", ".join(sorted(llm.model_names))[:128] or None,
                tokens=llm.tokens_used,
            )
        )
        s.commit()


def run_analysis(
    sessions: sessionmaker[Session],
    incident_id: uuid.UUID,
    provider: Provider,
    llm: AgentLLM,
    saver: Saver | None = None,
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
            "base_branch": run.branch or repo.default_branch,
            "workflow_name": run.workflow_name,
            "workflow_path": run.workflow_path,
            "job_name": failure.job_name,
            "step_name": failure.step_name,
            "primary_error": failure.primary_error,
            "category_hint": failure.category_hint,
            "log_excerpt": excerpt_to_text(failure.excerpt),
            "run_id": run.provider_run_id,
            "run_url": run.url,
            "attempts": 0,
        }
        log_path = failure.log_path
        with contextlib.suppress(Exception):  # history is an aid; never block an analysis on it
            initial["known_flaky"] = known_flaky_text(session, repo.id, run.id, failure.job_name)
        with contextlib.suppress(Exception):
            initial["past_fixes"] = _past_fixes(session, failure, incident_id)
    publish("incident.updated", incident_id=incident_id)
    progress = _Progress(sessions, incident_id, [])

    try:
        progress("fetch_context", "Loading the workflow file and the failing commit")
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

        tools = RepoTools(
            provider=provider,
            repo=ref,
            ref=run.commit_sha,
            log_path=log_path,
            base_ref=base_ref,
            similar=_similar_search(sessions, incident_id),
        )
        graph = build_graph(
            AgentDeps(
                llm=llm,
                tools=tools,
                report=progress,
                open_pr=_pr_opener(provider, ref),
                validate=make_validator(provider, ref),
            )
        )
        config = run_config(thread_id, str(incident_id), ref.full_name, "analyze")
        with _saver(saver) as cp:
            compiled = graph.compile(checkpointer=cp)
            final: AgentState = compiled.invoke(initial, config)
            paused = "human_review" in compiled.get_state(config).next
    except Exception as exc:
        _record_usage(sessions, incident_id, llm, "analyze")
        return _fail(sessions, incident_id, progress.steps, exc)
    _record_usage(sessions, incident_id, llm, "analyze")
    return _persist(sessions, incident_id, final, paused, progress.steps, llm)


def resume_analysis(
    sessions: sessionmaker[Session],
    incident_id: uuid.UUID,
    provider: Provider,
    llm: AgentLLM,
    review: dict[str, Any],
    saver: Saver | None = None,
) -> Incident:
    """Continue a paused analysis with the reviewer's decision (approve or regenerate)."""
    with sessions() as session:
        incident = session.get(Incident, incident_id)
        if incident is None or not incident.thread_id:
            raise AnalysisError("Incident has no analysis to resume")
        repo = incident.repository
        ref = RepoRef(repo.provider, repo.owner, repo.name)
        thread_id = incident.thread_id
        steps = list((incident.analysis or {}).get("steps", []))
        log_path = incident.failures[0].log_path if incident.failures else None
    progress = _Progress(sessions, incident_id, steps)
    tools = RepoTools(
        provider=provider, repo=ref, ref="", log_path=log_path, similar=_similar_search(sessions, incident_id)
    )
    graph = build_graph(
        AgentDeps(
            llm=llm,
            tools=tools,
            report=progress,
            open_pr=_pr_opener(provider, ref),
            validate=make_validator(provider, ref),
        )
    )
    config = run_config(thread_id, str(incident_id), ref.full_name, f"review.{review.get('decision')}")

    try:
        with _saver(saver) as cp:
            compiled = graph.compile(checkpointer=cp)
            snapshot = compiled.get_state(config)
            tools.ref = snapshot.values.get("commit_sha", "")
            if "human_review" in snapshot.next:
                final: AgentState = compiled.invoke(Command(resume=review), config)
            elif "create_pr" in snapshot.next:
                # A previous approval failed while opening the PR (e.g. a conflict): record the new
                # decision as the review step's output and continue from there.
                update: dict[str, Any] = {"review": review}
                if review.get("decision") == "regenerate":
                    update.update({"feedback": review.get("feedback"), "attempts": 0, "patch_error": None})
                compiled.update_state(config, update, as_node="human_review")
                final = compiled.invoke(None, config)
            else:
                raise AnalysisError("This analysis is not waiting for review. Re-analyse the incident.")
            paused = "human_review" in compiled.get_state(config).next
    except Exception as exc:
        _record_usage(sessions, incident_id, llm, "review")
        return _fail(sessions, incident_id, progress.steps, exc, review=review)
    _record_usage(sessions, incident_id, llm, "review")
    return _persist(sessions, incident_id, final, paused, progress.steps, llm, review=review)


def _fail(
    sessions: sessionmaker[Session],
    incident_id: uuid.UUID,
    steps: list[dict[str, str]],
    exc: Exception,
    review: dict[str, Any] | None = None,
) -> Incident:
    code, message = describe_failure(exc)
    log.exception("analysis.failed", incident_id=str(incident_id), reason=code)
    with sessions() as s:
        inc = s.get(Incident, incident_id)
        assert inc is not None
        if review and review.get("decision") == "approve":
            # The diagnosis and patch are still valid; only opening the PR failed. Let the reviewer retry.
            inc.status = IncidentStatus.AWAITING_REVIEW
            inc.analysis = {**(inc.analysis or {}), "steps": steps, "pr_error": message, "error_code": code}
        else:
            inc.status = IncidentStatus.FAILED
            inc.analysis = {
                **(inc.analysis or {}),
                "steps": steps,
                "error": message,
                "error_code": code,
                "awaiting_review": False,
                "finished_at": _now(),
            }
        s.commit()
        s.refresh(inc)
    publish("incident.updated", incident_id=incident_id)
    return inc


def _persist(
    sessions: sessionmaker[Session],
    incident_id: uuid.UUID,
    final: AgentState,
    paused: bool,
    steps: list[dict[str, str]],
    llm: AgentLLM,
    review: dict[str, Any] | None = None,
) -> Incident:
    c = final["classification"]
    detail = final.get("diagnosis") or final.get("recommendation") or {}
    patch = final.get("patch")
    pr = final.get("pr")
    models = sorted(llm.model_names)
    notification: tuple[str, str] | None = None
    with sessions() as session:
        incident = session.get(Incident, incident_id)
        assert incident is not None
        previous = incident.analysis or {}
        incident.category = c["category"]
        incident.confidence = c["confidence"]
        incident.root_cause = detail.get("root_cause")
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
            "model": ", ".join(models) or previous.get("model"),
            "tokens_used": int(previous.get("tokens_used") or 0) + llm.tokens_used if review else llm.tokens_used,
            "prompt_version": PROMPT_VERSION,
            "awaiting_review": paused,
            "finished_at": _now(),
        }
        latest = session.scalars(
            select(PatchProposal).where(PatchProposal.incident_id == incident_id).order_by(PatchProposal.version.desc())
        ).first()

        failure = incident.failures[0] if incident.failures else None
        if pr and review:
            memory.set_outcome(session, incident_id, "approved")
            approved = session.get(PatchProposal, uuid.UUID(str(review["patch_id"])))
            if approved is not None:
                approved.status = PatchStatus.APPROVED
            session.add(
                PullRequest(
                    incident_id=incident_id,
                    patch_id=uuid.UUID(str(review["patch_id"])),
                    provider_pr_number=pr["number"],
                    url=pr["url"],
                    branch=pr["branch"],
                    base_branch=pr["base_branch"],
                    head_sha=pr["head_sha"],
                    ci_status="pending",
                    checks={},
                    state="open",
                )
            )
            incident.status = IncidentStatus.PR_OPEN
            session.add(
                AuditLog(
                    actor=str(review.get("actor")),
                    action="pr.opened",
                    target=str(incident_id),
                    details={"url": pr["url"], "files": [f["path"] for f in pr["files"]]},
                )
            )
            notification = (f"Pull request opened for {incident.repository.full_name}: {pr['url']}", "")
        else:
            incident.status = IncidentStatus.AWAITING_REVIEW
            if patch:  # every run or regeneration is a new version, tied to the thread that can open its PR
                validation = patch.get("validation") or {}
                validation_status = validation.get("status") or "applies"
                if latest is not None and latest.status == PatchStatus.PROPOSED:
                    latest.status = PatchStatus.SUPERSEDED
                session.add(
                    PatchProposal(
                        incident_id=incident_id,
                        version=(latest.version if latest else 0) + 1,
                        diff=patch["diff"],
                        rationale={
                            "explanation": patch["explanation"],
                            "test_plan": patch["test_plan"],
                            "notes": patch["notes"],
                            "fix_strategy": detail.get("fix_strategy"),
                            "feedback": final.get("feedback"),
                            "validation": validation or None,
                            "confidence": patch_confidence(c["confidence"], validation.get("status")),
                        },
                        risk_level=patch["risk_level"],
                        files_changed=patch["files_changed"],
                        files=patch["files"],
                        status=PatchStatus.PROPOSED,
                        validation_status=validation_status,
                        validation_output=(
                            "\n".join(filter(None, [validation.get("summary"), validation.get("output")])) or None
                        ),
                        model=", ".join(models),
                        prompt_version=PROMPT_VERSION,
                        tokens_used=llm.tokens_used,
                    )
                )
                policy = settings_of(incident.repository)
                if not risk_allowed(policy, patch["risk_level"]):
                    session.flush()
                    newest = session.scalars(
                        select(PatchProposal)
                        .where(PatchProposal.incident_id == incident_id)
                        .order_by(PatchProposal.version.desc())
                    ).first()
                    assert newest is not None
                    newest.rationale = {
                        **newest.rationale,
                        "policy": (
                            f"This is a {patch['risk_level']}-risk patch and {incident.repository.full_name} only "
                            f"allows {policy.max_risk}-risk patches to become pull requests. Apply it by hand, "
                            "or change the repository's risk policy."
                        ),
                    }
                verdict = {"verified": "verified", "failed": "NOT passing"}.get(validation_status, "unverified")
                notification = (
                    f"Patch ready for review ({c['category']}, {verdict}) in "
                    f"{incident.repository.full_name}: {incident.summary}",
                    f"/incidents/{incident_id}",
                )
            with contextlib.suppress(Exception):
                memory.remember(
                    session,
                    incident,
                    get_embedder(),
                    error=failure.primary_error if failure else None,
                    signature=failure.error_signature if failure else None,
                    fix_summary=(patch or {}).get("explanation") or detail.get("suggested_action"),
                    fix_diff=(patch or {}).get("diff"),
                    files=(patch or {}).get("files_changed", []),
                    outcome="proposed" if patch else "recommended",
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
    if notification:
        notify(*notification)
    log.info("analysis.saved", incident_id=str(incident_id), category=c["category"], paused=paused, pr=bool(pr))
    return incident
