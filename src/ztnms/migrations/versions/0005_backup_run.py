"""Core: scheduled database backups made by the zt-backup service (ADR-027 D2).

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "backup_run",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("scheduled_for", sa.Date),
        sa.Column("requested_by", sa.Integer),
        sa.Column("requested_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", TS),
        sa.Column("finished_at", TS),
        sa.Column("filename", sa.String(255)),
        sa.Column("size_bytes", sa.BigInteger),
        sa.Column("error", sa.Text),
        sa.PrimaryKeyConstraint("id", name="pk_backup_run"),
        sa.UniqueConstraint("scheduled_for", name="uq_backup_run_scheduled_for"),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["app_user.id"],
            name="fk_backup_run_requested_by_app_user",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_backup_run_status", "backup_run", ["status"])


def downgrade() -> None:
    op.drop_index("ix_backup_run_status", table_name="backup_run")
    op.drop_table("backup_run")
