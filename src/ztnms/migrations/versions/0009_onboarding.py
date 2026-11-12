"""Core: policies, onboarding pipeline, candidates, discovered components and catalog (M4).

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)
JSONB = postgresql.JSONB


def _fk(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=f"fk_{table}_{column}_{target}", ondelete=ondelete
    )


def upgrade() -> None:
    op.add_column("node", sa.Column("hint_vendor", sa.String(64)))
    op.add_column("node", sa.Column("hint_model", sa.String(128)))

    op.create_table(
        "policy",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("scope", sa.String(8), nullable=False),
        sa.Column("site_id", sa.Integer),
        sa.Column("role", sa.String(16)),
        sa.Column("node_id", sa.Integer),
        sa.Column("settings", JSONB, nullable=False, server_default="{}"),
        sa.Column("updated_by", sa.Integer),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_policy"),
        _fk("policy", "site_id", "site", "CASCADE"),
        _fk("policy", "node_id", "node", "CASCADE"),
        _fk("policy", "updated_by", "app_user", "SET NULL"),
        sa.CheckConstraint(
            "(scope = 'global' AND site_id IS NULL AND role IS NULL AND node_id IS NULL)"
            " OR (scope = 'site' AND site_id IS NOT NULL AND role IS NULL AND node_id IS NULL)"
            " OR (scope = 'role' AND role IS NOT NULL AND site_id IS NULL AND node_id IS NULL)"
            " OR (scope = 'node' AND node_id IS NOT NULL AND site_id IS NULL AND role IS NULL)",
            name="ck_policy_scope",
        ),
    )
    op.create_index(
        "uq_policy_global",
        "policy",
        ["scope"],
        unique=True,
        postgresql_where=sa.text("scope = 'global'"),
    )
    op.create_index("uq_policy_site", "policy", ["site_id"], unique=True)
    op.create_index("uq_policy_role", "policy", ["role"], unique=True)
    op.create_index("uq_policy_node", "policy", ["node_id"], unique=True)

    op.create_table(
        "node_candidate",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("batch", sa.String(36), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("line_no", sa.Integer),
        sa.Column("mgmt_ip", postgresql.INET),
        sa.Column("data", JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("problem", sa.Text),
        sa.Column("node_id", sa.Integer),
        sa.Column("created_by", sa.Integer),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("decided_by", sa.Integer),
        sa.Column("decided_at", TS),
        sa.PrimaryKeyConstraint("id", name="pk_node_candidate"),
        _fk("node_candidate", "node_id", "node", "SET NULL"),
        _fk("node_candidate", "created_by", "app_user", "SET NULL"),
        _fk("node_candidate", "decided_by", "app_user", "SET NULL"),
    )
    op.create_index("ix_node_candidate_batch", "node_candidate", ["batch"])
    op.create_index("ix_node_candidate_status", "node_candidate", ["status"])

    op.create_table(
        "node_stage",
        sa.Column("node_id", sa.Integer, nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("reason", sa.Text),
        sa.Column("queued_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", TS),
        sa.Column("finished_at", TS),
        sa.Column("duration_ms", sa.Integer),
        sa.Column("result", JSONB, nullable=False, server_default="{}"),
        sa.PrimaryKeyConstraint("node_id", "stage", name="pk_node_stage"),
        _fk("node_stage", "node_id", "node", "CASCADE"),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'ok', 'failed', 'skipped', 'blocked')",
            name="ck_node_stage_status",
        ),
    )
    op.create_index("ix_node_stage_status", "node_stage", ["status"])

    op.create_table(
        "node_component",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("node_id", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("key", sa.String(255), nullable=False),
        sa.Column("snmp_index", sa.String(128)),
        sa.Column("name", sa.String(255)),
        sa.Column("attrs", JSONB, nullable=False, server_default="{}"),
        sa.Column("valid_from", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("valid_to", TS),
        sa.Column("last_seen_at", TS),
        sa.PrimaryKeyConstraint("id", name="pk_node_component"),
        _fk("node_component", "node_id", "node", "CASCADE"),
    )
    op.create_index("ix_node_component_node_id", "node_component", ["node_id"])
    op.create_index(
        "uq_node_component_current",
        "node_component",
        ["node_id", "kind", "key"],
        unique=True,
        postgresql_where=sa.text("valid_to IS NULL"),
    )

    op.create_table(
        "catalog_item",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("node_id", sa.Integer, nullable=False),
        sa.Column("component_id", sa.Integer),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("metric_key", sa.String(64), nullable=False),
        sa.Column("instance", sa.String(255), nullable=False, server_default=""),
        sa.Column("oid", sa.String(255), nullable=False),
        sa.Column("value_type", sa.String(16), nullable=False),
        sa.Column("unit", sa.String(16)),
        sa.Column("recommended", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("suggested_interval_s", sa.Integer, nullable=False),
        sa.Column("discovered_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", TS),
        sa.Column("gone_at", TS),
        sa.Column("attrs", JSONB, nullable=False, server_default="{}"),
        sa.PrimaryKeyConstraint("id", name="pk_catalog_item"),
        sa.UniqueConstraint(
            "node_id", "metric_key", "instance", name="uq_catalog_item_node_id_metric_key_instance"
        ),
        _fk("catalog_item", "node_id", "node", "CASCADE"),
        _fk("catalog_item", "component_id", "node_component", "SET NULL"),
    )
    op.create_index("ix_catalog_item_node_id", "catalog_item", ["node_id"])

    op.create_table(
        "monitored_item",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("catalog_item_id", sa.Integer, nullable=False),
        sa.Column("interval_s", sa.Integer, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("origin", sa.String(8), nullable=False),
        sa.Column("created_by", sa.Integer),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("thresholds_override", JSONB),
        sa.PrimaryKeyConstraint("id", name="pk_monitored_item"),
        sa.UniqueConstraint("catalog_item_id", name="uq_monitored_item_catalog_item_id"),
        _fk("monitored_item", "catalog_item_id", "catalog_item", "CASCADE"),
        _fk("monitored_item", "created_by", "app_user", "SET NULL"),
    )


def downgrade() -> None:
    op.drop_table("monitored_item")
    op.drop_table("catalog_item")
    op.drop_table("node_component")
    op.drop_table("node_stage")
    op.drop_table("node_candidate")
    op.drop_table("policy")
    op.drop_column("node", "hint_model")
    op.drop_column("node", "hint_vendor")
