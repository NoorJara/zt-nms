"""Core: ``system_stat``, small JSON snapshots that processes write about themselves (M9, ADR-042).

The trap receiver runs in its own process, so the collector of the worker cannot read its in-memory
counters: ``zt-trapd`` writes one row per minute here and the collector reads the latest one.
The internal node ``zt-nms-self`` itself needs no schema change (``node.origin = 'internal'`` and
``monitored_item.origin = 'internal'``).

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "system_stat",
        sa.Column("id", sa.BigInteger, autoincrement=True, nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("data", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.PrimaryKeyConstraint("id", name="pk_system_stat"),
    )
    op.create_index("ix_system_stat_source_at", "system_stat", ["source", "at"])


def downgrade() -> None:
    op.drop_table("system_stat")
