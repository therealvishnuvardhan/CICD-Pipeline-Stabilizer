"""phase 3 review and pull requests

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-06 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.add_column("patch_proposals", sa.Column("files", JSON, nullable=False, server_default="[]"))
    op.add_column(
        "patch_proposals", sa.Column("status", sa.String(length=16), nullable=False, server_default="proposed")
    )
    op.add_column("pull_requests", sa.Column("base_branch", sa.String(length=255), nullable=True))
    op.add_column("pull_requests", sa.Column("head_sha", sa.String(length=64), nullable=True))
    op.add_column("pull_requests", sa.Column("checks", JSON, nullable=False, server_default="{}"))
    op.add_column("pull_requests", sa.Column("state", sa.String(length=16), nullable=False, server_default="open"))
    op.create_index(op.f("ix_pull_requests_branch"), "pull_requests", ["branch"], unique=False)
    # Reviews can happen without a patch (e.g. "regenerate" after the agent could not produce one).
    op.add_column("approvals", sa.Column("incident_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_approvals_incident_id_incidents"),
        "approvals",
        "incidents",
        ["incident_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.alter_column("approvals", "patch_id", existing_type=sa.Uuid(), nullable=True)


def downgrade() -> None:
    op.alter_column("approvals", "patch_id", existing_type=sa.Uuid(), nullable=False)
    op.drop_constraint(op.f("fk_approvals_incident_id_incidents"), "approvals", type_="foreignkey")
    op.drop_column("approvals", "incident_id")
    op.drop_index(op.f("ix_pull_requests_branch"), table_name="pull_requests")
    for column in ("state", "checks", "head_sha", "base_branch"):
        op.drop_column("pull_requests", column)
    op.drop_column("patch_proposals", "status")
    op.drop_column("patch_proposals", "files")
