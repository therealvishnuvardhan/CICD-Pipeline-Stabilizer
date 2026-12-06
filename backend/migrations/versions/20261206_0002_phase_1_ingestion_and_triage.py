"""phase 1 ingestion and triage

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-06 11:08:32.075271
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("failure_events", sa.Column("provider_job_id", sa.BigInteger(), nullable=True))
    op.add_column("failure_events", sa.Column("job_url", sa.Text(), nullable=True))
    op.add_column(
        "failure_events",
        sa.Column(
            "excerpt",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
            server_default="[]",
        ),
    )
    op.add_column("failure_events", sa.Column("primary_error", sa.Text(), nullable=True))
    op.add_column("failure_events", sa.Column("category_hint", sa.String(length=32), nullable=True))
    op.add_column("failure_events", sa.Column("redactions", sa.Integer(), nullable=False, server_default="0"))
    op.add_column(
        "incidents", sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())
    )
    op.create_index(op.f("ix_incidents_last_seen_at"), "incidents", ["last_seen_at"], unique=False)
    op.add_column("pipeline_runs", sa.Column("workflow_path", sa.String(length=255), nullable=True))
    op.create_unique_constraint(
        "uq_pipeline_runs_repo_run_attempt", "pipeline_runs", ["repository_id", "provider_run_id", "run_attempt"]
    )
    op.create_unique_constraint("uq_repositories_provider_owner_name", "repositories", ["provider", "owner", "name"])


def downgrade() -> None:
    op.drop_constraint("uq_repositories_provider_owner_name", "repositories", type_="unique")
    op.drop_constraint("uq_pipeline_runs_repo_run_attempt", "pipeline_runs", type_="unique")
    op.drop_column("pipeline_runs", "workflow_path")
    op.drop_index(op.f("ix_incidents_last_seen_at"), table_name="incidents")
    op.drop_column("incidents", "last_seen_at")
    op.drop_column("failure_events", "redactions")
    op.drop_column("failure_events", "category_hint")
    op.drop_column("failure_events", "primary_error")
    op.drop_column("failure_events", "excerpt")
    op.drop_column("failure_events", "job_url")
    op.drop_column("failure_events", "provider_job_id")
