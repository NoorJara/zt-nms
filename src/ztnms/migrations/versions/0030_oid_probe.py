"""OID probes from «Ver brechas»: test an OID on several nodes, review, then activate (ADR-065).

``oid_probe`` is one run (the OID, the metric name, type, unit and interval the operator proposed,
the selection once confirmed); ``oid_probe_result`` holds what each node answered, so the activation
applies to the SAVED results and can be validated against them. Additive; reversible.

Revision ID: 0030
Revises: 0029
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "oid_probe",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("batch", sa.String(36), nullable=True, index=True),
        sa.Column(
            "user_id", sa.Integer, sa.ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("oid", sa.String(200), nullable=False),
        sa.Column("name_oid", sa.String(200), nullable=True),
        sa.Column("value_type", sa.String(8), nullable=False),
        sa.Column("unit", sa.String(16), nullable=True),
        sa.Column("interval_s", sa.Integer, nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="queued", index=True),
        sa.Column("total", sa.Integer, nullable=False, server_default="0"),
        sa.Column("done", sa.Integer, nullable=False, server_default="0"),
        sa.Column("message", sa.String(300), nullable=True),
        sa.Column("selection", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("applied", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "oid_probe_result",
        sa.Column(
            "probe_id",
            sa.Integer,
            sa.ForeignKey("oid_probe.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "node_id", sa.Integer, sa.ForeignKey("node.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending", index=True),
        sa.Column("message", sa.String(400), nullable=True),
        sa.Column("is_table", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("instances", postgresql.JSONB, nullable=False, server_default="[]"),
        sa.Column("detected_type", sa.String(24), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("oid_probe_result")
    op.drop_table("oid_probe")
