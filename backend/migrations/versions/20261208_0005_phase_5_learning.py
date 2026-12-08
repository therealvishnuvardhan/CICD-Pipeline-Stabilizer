"""phase 5 learning: outcomes, incident memory, test results, llm usage

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column("incidents", sa.Column("outcome", sa.String(length=32), nullable=True))
    op.add_column("incidents", sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "incident_memory",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("incident_id", sa.Uuid(), sa.ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_id", sa.Uuid(), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category", sa.String(length=32)),
        sa.Column("error_signature", sa.Text()),
        sa.Column("root_cause", sa.Text()),
        sa.Column("fix_summary", sa.Text()),
        sa.Column("fix_diff", sa.Text()),
        sa.Column("files", JSON, nullable=False, server_default="[]"),
        sa.Column("outcome", sa.String(length=32), nullable=False, server_default="proposed"),
        sa.Column("embedding", Vector(768)),
        sa.Column("embedding_model", sa.String(length=64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("incident_id", name="uq_incident_memory_incident_id"),
    )
    op.create_index("ix_incident_memory_repository_id", "incident_memory", ["repository_id"])
    op.create_index("ix_incident_memory_outcome", "incident_memory", ["outcome"])
    # Approximate nearest-neighbour index for cosine similarity.
    op.execute("CREATE INDEX ix_incident_memory_embedding ON incident_memory USING hnsw (embedding vector_cosine_ops)")

    op.create_table(
        "test_results",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("repository_id", sa.Uuid(), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("pipeline_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("commit_sha", sa.String(length=64), nullable=False),
        sa.Column("workflow_name", sa.String(length=255), nullable=False),
        sa.Column("job_name", sa.String(length=255), nullable=False),
        sa.Column("test_name", sa.String(length=500), nullable=False),
        sa.Column("framework", sa.String(length=32)),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ("repository_id", "commit_sha", "test_name", "created_at"):
        op.create_index(f"ix_test_results_{col}", "test_results", [col])

    op.create_table(
        "llm_usage",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("repository_id", sa.Uuid(), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("incident_id", sa.Uuid(), sa.ForeignKey("incidents.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=128)),
        sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_llm_usage_repository_id", "llm_usage", ["repository_id"])
    op.create_index("ix_llm_usage_created_at", "llm_usage", ["created_at"])

    # Backfill: incidents already resolved get an outcome and an approximate resolution time.
    op.execute(
        "UPDATE incidents SET outcome = CASE WHEN EXISTS (SELECT 1 FROM pull_requests p WHERE p.incident_id ="
        " incidents.id AND p.merged) THEN 'fixed_by_pr' ELSE 'resolved_manually' END, resolved_at = updated_at"
        " WHERE status = 'resolved'"
    )
    op.execute("UPDATE incidents SET outcome = 'patch_rejected', resolved_at = updated_at WHERE status = 'rejected'")


def downgrade() -> None:
    op.drop_table("llm_usage")
    op.drop_table("test_results")
    op.drop_table("incident_memory")
    op.drop_column("incidents", "resolved_at")
    op.drop_column("incidents", "outcome")
