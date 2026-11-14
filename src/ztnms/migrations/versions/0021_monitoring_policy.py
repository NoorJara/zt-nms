"""Core: monitoring policies (M10): saved selections of WHAT to activate, applied in bulk.

A ``monitoring_policy`` has rules (category + a closed set of selectors + interval) and bindings
(vendor | pop | role | node) so what is discovered later is activated by itself. Rules never hold
OIDs or metric names (ADR-024): they choose among what each node's catalog really has.

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "monitoring_policy",
        sa.Column("id", sa.Integer, autoincrement=True, nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        sa.Column("created_by", sa.Integer, nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_monitoring_policy"),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["app_user.id"],
            name="fk_monitoring_policy_created_by_app_user",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("name", name="uq_monitoring_policy_name"),
    )
    op.create_table(
        "monitoring_policy_rule",
        sa.Column("id", sa.Integer, autoincrement=True, nullable=False),
        sa.Column("policy_id", sa.Integer, nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("match", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("interval_s", sa.Integer, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_monitoring_policy_rule"),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["monitoring_policy.id"],
            name="fk_monitoring_policy_rule_policy_id_monitoring_policy",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("policy_id", "category", name="uq_mp_rule_policy_category"),
    )
    op.create_table(
        "monitoring_policy_binding",
        sa.Column("id", sa.Integer, autoincrement=True, nullable=False),
        sa.Column("policy_id", sa.Integer, nullable=False),
        sa.Column("scope_type", sa.String(8), nullable=False),
        sa.Column("scope_value", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_monitoring_policy_binding"),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["monitoring_policy.id"],
            name="fk_monitoring_policy_binding_policy_id_monitoring_policy",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("policy_id", "scope_type", "scope_value", name="uq_mp_binding_scope"),
    )
    op.create_index(
        "ix_mp_binding_scope", "monitoring_policy_binding", ["scope_type", "scope_value"]
    )


def downgrade() -> None:
    op.drop_table("monitoring_policy_binding")
    op.drop_table("monitoring_policy_rule")
    op.drop_table("monitoring_policy")
