"""Core data model (see docs/CICD_Pipeline_Stabilizer_Plan.pdf, section 9).

Phase 0 creates the tables; later phases fill them. Phase 5 adds outcomes, incident memory
(embeddings for similar-incident search), test results (flaky-test detection) and LLM usage.
"""

import enum
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, Timestamps, UUIDPk
from app.db.vector import EMBEDDING_DIM, VectorType


def _utcnow() -> datetime:
    return datetime.now(UTC)


class IncidentStatus(enum.StrEnum):
    NEW = "new"
    ANALYZING = "analyzing"
    AWAITING_REVIEW = "awaiting_review"
    APPROVED = "approved"
    PR_OPEN = "pr_open"
    RESOLVED = "resolved"
    REJECTED = "rejected"
    FAILED = "failed"


class PatchStatus(enum.StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"  # a newer version replaced it


class Outcome(enum.StrEnum):
    """How an incident ended: the learning signal for Phase 5 (and the basis of MTTR)."""

    FIXED_BY_PR = "fixed_by_pr"  # our pull request was merged
    PR_CLOSED = "pr_closed"  # our pull request was closed without merging
    PATCH_REJECTED = "patch_rejected"
    RESOLVED_MANUALLY = "resolved_manually"
    PASSED_ON_RERUN = "passed_on_rerun"  # the same commit later passed: flaky or infrastructure


class FailureCategory(enum.StrEnum):
    CODE_BUG = "code_bug"
    FLAKY_TEST = "flaky_test"
    DEPENDENCY = "dependency"
    PIPELINE_CONFIG = "pipeline_config"
    LINT = "lint"
    INFRA = "infra"
    BUILD_TOOLING = "build_tooling"
    UNKNOWN = "unknown"


class WebhookDelivery(UUIDPk, Base):
    """Every webhook we accept, stored raw. Gives idempotency and a replay/debug trail."""

    __tablename__ = "webhook_deliveries"

    provider: Mapped[str] = mapped_column(String(32))
    delivery_id: Mapped[str] = mapped_column(String(128), unique=True)
    event: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processing_error: Mapped[str | None] = mapped_column(Text)


class Repository(UUIDPk, Timestamps, Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("provider", "owner", "name", name="uq_repositories_provider_owner_name"),)

    provider: Mapped[str] = mapped_column(String(32), default="github")
    owner: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    default_branch: Mapped[str] = mapped_column(String(255), default="main")
    installation_id: Mapped[int | None] = mapped_column(BigInteger)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)

    runs: Mapped[list["PipelineRun"]] = relationship(back_populates="repository")

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


class PipelineRun(UUIDPk, Timestamps, Base):
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        UniqueConstraint("repository_id", "provider_run_id", "run_attempt", name="uq_pipeline_runs_repo_run_attempt"),
    )

    repository_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    provider_run_id: Mapped[int] = mapped_column(BigInteger, index=True)
    run_attempt: Mapped[int] = mapped_column(Integer, default=1)
    workflow_name: Mapped[str] = mapped_column(String(255))
    workflow_path: Mapped[str | None] = mapped_column(String(255))
    commit_sha: Mapped[str] = mapped_column(String(64))
    branch: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32))
    conclusion: Mapped[str | None] = mapped_column(String(32))
    url: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    repository: Mapped[Repository] = relationship(back_populates="runs")
    failures: Mapped[list["FailureEvent"]] = relationship(back_populates="run")


class FailureEvent(UUIDPk, Timestamps, Base):
    __tablename__ = "failure_events"

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline_runs.id", ondelete="CASCADE"))
    incident_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("incidents.id", ondelete="SET NULL"))
    provider_job_id: Mapped[int | None] = mapped_column(BigInteger)
    job_name: Mapped[str] = mapped_column(String(255))
    job_url: Mapped[str | None] = mapped_column(Text)
    step_name: Mapped[str | None] = mapped_column(String(255))
    log_path: Mapped[str | None] = mapped_column(Text)
    excerpt: Mapped[list[Any]] = mapped_column(JSONType, default=list)  # [{n, text, hl} | null (gap)]
    primary_error: Mapped[str | None] = mapped_column(Text)
    error_signature: Mapped[str | None] = mapped_column(Text)
    fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)
    category_hint: Mapped[str | None] = mapped_column(String(32))
    redactions: Mapped[int] = mapped_column(Integer, default=0)

    run: Mapped[PipelineRun] = relationship(back_populates="failures")

    @property
    def has_log(self) -> bool:
        return self.log_path is not None


class Incident(UUIDPk, Timestamps, Base):
    __tablename__ = "incidents"

    repository_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), default=IncidentStatus.NEW, index=True)
    category: Mapped[str | None] = mapped_column(String(32))
    confidence: Mapped[float | None] = mapped_column(Float)
    summary: Mapped[str | None] = mapped_column(Text)
    root_cause: Mapped[str | None] = mapped_column(Text)
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONType)  # agent output and progress steps
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    thread_id: Mapped[str | None] = mapped_column(String(128))  # LangGraph checkpoint thread
    outcome: Mapped[str | None] = mapped_column(String(32))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    repository: Mapped[Repository] = relationship()
    failures: Mapped[list["FailureEvent"]] = relationship(order_by="FailureEvent.created_at.desc()")
    patches: Mapped[list["PatchProposal"]] = relationship(
        back_populates="incident", order_by="PatchProposal.version.desc()"
    )
    pull_requests: Mapped[list["PullRequest"]] = relationship(order_by="PullRequest.created_at.desc()")
    approvals: Mapped[list["Approval"]] = relationship(order_by="Approval.created_at.desc()")


class PatchProposal(UUIDPk, Timestamps, Base):
    __tablename__ = "patch_proposals"

    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    diff: Mapped[str] = mapped_column(Text)
    rationale: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    risk_level: Mapped[str | None] = mapped_column(String(16))
    files_changed: Mapped[list[str]] = mapped_column(JSONType, default=list)
    # [{path, original, updated}]: full contents, so the UI can show an editable diff and the PR can commit them
    files: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    status: Mapped[str] = mapped_column(String(16), default=PatchStatus.PROPOSED)
    validation_status: Mapped[str] = mapped_column(String(16), default="pending")
    validation_output: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    tokens_used: Mapped[int | None] = mapped_column(Integer)

    incident: Mapped[Incident] = relationship(back_populates="patches")


class Approval(UUIDPk, Timestamps, Base):
    __tablename__ = "approvals"

    incident_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"))
    patch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("patch_proposals.id", ondelete="CASCADE"))
    actor: Mapped[str] = mapped_column(String(255))
    decision: Mapped[str] = mapped_column(String(16))  # approve / reject / regenerate
    feedback: Mapped[str | None] = mapped_column(Text)
    edited_diff: Mapped[str | None] = mapped_column(Text)


class PullRequest(UUIDPk, Timestamps, Base):
    __tablename__ = "pull_requests"

    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"))
    patch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patch_proposals.id", ondelete="CASCADE"))
    provider_pr_number: Mapped[int] = mapped_column(Integer)
    url: Mapped[str] = mapped_column(Text)
    branch: Mapped[str] = mapped_column(String(255), index=True)
    base_branch: Mapped[str | None] = mapped_column(String(255))
    head_sha: Mapped[str | None] = mapped_column(String(64))
    ci_status: Mapped[str | None] = mapped_column(String(32))  # pending / success / failure
    checks: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)  # workflow name -> conclusion
    state: Mapped[str] = mapped_column(String(16), default="open")  # open / closed / merged
    merged: Mapped[bool] = mapped_column(Boolean, default=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    actor: Mapped[str] = mapped_column(String(255))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(255))
    details: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


class IncidentMemory(UUIDPk, Timestamps, Base):
    """What the agent learned from one incident, embedded for similar-incident search."""

    __tablename__ = "incident_memory"

    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"), unique=True)
    repository_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    category: Mapped[str | None] = mapped_column(String(32))
    error_signature: Mapped[str | None] = mapped_column(Text)
    root_cause: Mapped[str | None] = mapped_column(Text)
    fix_summary: Mapped[str | None] = mapped_column(Text)  # patch explanation or recommended action
    fix_diff: Mapped[str | None] = mapped_column(Text)  # the accepted diff (clipped)
    files: Mapped[list[str]] = mapped_column(JSONType, default=list)
    # proposed / recommended / approved / merged / rejected / closed
    outcome: Mapped[str] = mapped_column(String(32), default="proposed", index=True)
    embedding: Mapped[list[float] | None] = mapped_column(VectorType(EMBEDDING_DIM))
    embedding_model: Mapped[str | None] = mapped_column(String(64))

    incident: Mapped[Incident] = relationship()
    repository: Mapped[Repository] = relationship()


class TestResult(UUIDPk, Base):
    """One test's result in one job of one run. Failures come from logs and JUnit reports; a later green run
    of the same commit records them as passed. A test with both results on one commit is flaky."""

    __tablename__ = "test_results"
    __test__ = False  # not a pytest test class

    repository_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline_runs.id", ondelete="CASCADE"))
    commit_sha: Mapped[str] = mapped_column(String(64), index=True)
    workflow_name: Mapped[str] = mapped_column(String(255))
    job_name: Mapped[str] = mapped_column(String(255))
    test_name: Mapped[str] = mapped_column(String(500), index=True)
    framework: Mapped[str | None] = mapped_column(String(32))
    outcome: Mapped[str] = mapped_column(String(16))  # failed / passed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class LLMUsage(UUIDPk, Base):
    """Tokens spent per analysis: the metrics dashboard and per-repository daily budgets read this."""

    __tablename__ = "llm_usage"

    repository_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    incident_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("incidents.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(32))  # analyze / review
    model: Mapped[str | None] = mapped_column(String(128))
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
