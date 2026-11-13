"""Core: background import jobs with progress and staggered discovery (M8, ADR-037).

An Excel import is confirmed as a JOB the worker runs in chunks (commit per chunk, resumable after a
crash: the candidates' own status is the checkpoint). After creating the nodes it can queue their
onboarding in waves, never more than ``ZTNMS_IMPORT_DISCOVERY_CONCURRENCY`` at a time.

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "import_job",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("batch", sa.String(36), nullable=False),
        sa.Column("user_id", sa.Integer),
        sa.Column("status", sa.String(12), nullable=False, server_default="queued"),
        sa.Column("phase", sa.String(12), nullable=False, server_default="create"),
        sa.Column("discover", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("cancel_requested", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("total", sa.Integer, nullable=False, server_default="0"),
        sa.Column("done", sa.Integer, nullable=False, server_default="0"),
        sa.Column("nodes_created", sa.Integer, nullable=False, server_default="0"),
        sa.Column("to_discover", sa.Integer, nullable=False, server_default="0"),
        sa.Column("discover_cursor", sa.Integer, nullable=False, server_default="0"),
        sa.Column("discovered", sa.Integer, nullable=False, server_default="0"),
        sa.Column("message", sa.String(300)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("id", name="pk_import_job"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app_user.id"], name="fk_import_job_user_id", ondelete="SET NULL"
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed', 'cancelled')",
            name="ck_import_job_status",
        ),
        sa.CheckConstraint("phase IN ('create', 'discover')", name="ck_import_job_phase"),
    )
    op.create_index("ix_import_job_batch", "import_job", ["batch"])
    op.create_index("ix_import_job_status", "import_job", ["status"])


def downgrade() -> None:
    op.drop_table("import_job")
