"""Incident memory: what the agent concluded about past failures, and how each one ended.

Every analysed incident is remembered (root cause, fix, files) with an embedding of its error. When a new
failure arrives the agent sees the most similar past incidents whose fix was accepted (few-shot examples),
and can search all of them with the `search_similar_incidents` tool. Outcomes (approved, merged, rejected)
are recorded as they happen, so rejected ideas are not suggested again as good examples.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Float, bindparam, select
from sqlalchemy.orm import Session

from app.db.models import Incident, IncidentMemory, Outcome
from app.db.vector import EMBEDDING_DIM
from app.llm.embeddings import Embedder, cosine
from app.log import get_logger

log = get_logger(__name__)

ACCEPTED = ("approved", "merged")
MAX_DIFF = 4000

# incident outcome -> memory outcome
_FROM_INCIDENT = {
    Outcome.FIXED_BY_PR: "merged",
    Outcome.PR_CLOSED: "closed",
    Outcome.PATCH_REJECTED: "rejected",
}


@dataclass
class Similar:
    incident_id: uuid.UUID
    repo: str
    score: float
    category: str | None
    error_signature: str | None
    root_cause: str | None
    fix_summary: str | None
    fix_diff: str | None
    files: list[str]
    outcome: str
    created_at: datetime


def memory_text(error: str | None, signature: str | None) -> str:
    """What gets embedded: the error as CI reported it. A new failure has nothing else yet (no root cause),
    so matching on the error alone compares like with like; the root cause and fix ride along as data."""
    return "\n".join(dict.fromkeys(filter(None, [error, signature])))[:4000]


def _embed(embedder: Embedder, text: str) -> list[float] | None:
    try:
        return embedder.embed([text])[0]
    except Exception as exc:  # memory is an aid: never fail an analysis because embedding failed
        log.warning("memory.embed_failed", embedder=embedder.name, error=str(exc)[:200])
        return None


def remember(
    session: Session,
    incident: Incident,
    embedder: Embedder,
    *,
    error: str | None,
    signature: str | None,
    fix_summary: str | None,
    fix_diff: str | None,
    files: list[str],
    outcome: str,
) -> IncidentMemory:
    row = session.scalar(select(IncidentMemory).where(IncidentMemory.incident_id == incident.id))
    if row is None:
        row = IncidentMemory(incident_id=incident.id, repository_id=incident.repository_id)
        session.add(row)
    row.category = incident.category
    row.error_signature = signature or error
    row.root_cause = incident.root_cause
    row.fix_summary = fix_summary
    row.fix_diff = (fix_diff or "")[:MAX_DIFF] or None
    row.files = files
    row.outcome = outcome
    vector = _embed(embedder, memory_text(error, signature))
    if vector is not None:
        row.embedding, row.embedding_model = vector, embedder.name
    return row


def set_outcome(session: Session, incident_id: uuid.UUID, outcome: str) -> None:
    row = session.scalar(select(IncidentMemory).where(IncidentMemory.incident_id == incident_id))
    if row is not None:
        row.outcome = outcome


def close_incident(session: Session, incident: Incident, outcome: Outcome) -> None:
    """Record how an incident ended (feeds MTTR and the memory's accepted / rejected signal)."""
    incident.outcome = outcome.value
    incident.resolved_at = incident.resolved_at or datetime.now(UTC)
    if outcome in _FROM_INCIDENT:
        set_outcome(session, incident.id, _FROM_INCIDENT[outcome])


def search(
    session: Session,
    embedder: Embedder,
    text: str,
    *,
    limit: int = 5,
    outcomes: tuple[str, ...] | None = None,
    exclude: uuid.UUID | None = None,
    vector: list[float] | None = None,
) -> list[Similar]:
    """Past incidents most similar to `text`, best first, across all repositories."""
    vector = vector or _embed(embedder, text)
    if vector is None:
        return []
    q = select(IncidentMemory).where(
        IncidentMemory.embedding.is_not(None), IncidentMemory.embedding_model == embedder.name
    )
    if outcomes:
        q = q.where(IncidentMemory.outcome.in_(outcomes))
    if exclude:
        q = q.where(IncidentMemory.incident_id != exclude)

    if session.get_bind().dialect.name == "postgresql":
        from pgvector.sqlalchemy import Vector

        distance = IncidentMemory.embedding.op("<=>", return_type=Float)(
            bindparam("query_vector", vector, type_=Vector(EMBEDDING_DIM))
        )
        rows = [
            (r, 1.0 - float(d)) for r, d in session.execute(q.add_columns(distance).order_by(distance).limit(limit))
        ]
    else:  # SQLite (tests): compare in Python
        scored = [(r, cosine(vector, r.embedding or [])) for r in session.scalars(q)]
        rows = sorted(scored, key=lambda x: x[1], reverse=True)[:limit]

    return [
        Similar(
            incident_id=r.incident_id,
            repo=r.repository.full_name,
            score=round(score, 3),
            category=r.category,
            error_signature=r.error_signature,
            root_cause=r.root_cause,
            fix_summary=r.fix_summary,
            fix_diff=r.fix_diff,
            files=list(r.files or []),
            outcome=r.outcome,
            created_at=r.created_at,
        )
        for r, score in rows
    ]


def format_examples(items: list[Similar]) -> str:
    """Accepted past fixes as prompt text (treated as data by the model, like the logs)."""
    blocks = []
    for i, s in enumerate(items, 1):
        block = [
            f"Example {i} ({s.repo}, {s.category}, similarity {s.score:.2f}, fix {s.outcome}):",
            f"Error: {(s.error_signature or '')[:400]}",
            f"Root cause: {(s.root_cause or '')[:600]}",
            f"Fix: {(s.fix_summary or '')[:400]}",
        ]
        if s.fix_diff:
            block += ["```diff", s.fix_diff[:1500], "```"]
        blocks.append("\n".join(block))
    return "\n\n".join(blocks)


def format_search(items: list[Similar]) -> str:
    if not items:
        return "No similar past incidents found."
    lines = []
    for s in items:
        lines.append(
            f"- [{s.score:.2f}] {s.repo} {s.created_at:%Y-%m-%d} {s.category} (fix {s.outcome}): "
            f"{(s.root_cause or s.error_signature or '')[:300]}"
            + (f"\n  Fix: {(s.fix_summary or '')[:300]}" if s.fix_summary else "")
            + (f"\n  Files: {', '.join(s.files)}" if s.files else "")
        )
    return "\n".join(lines)
