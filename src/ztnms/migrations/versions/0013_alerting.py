"""Core: alert rules, alerts, labels and the append-only alert event log (M7, ADR-036).

* ``alert_rule``  operator-defined rules/overrides (defaults and vendor rules live in YAML files).
* ``alert``       the CURRENT state of each alert (active -> acknowledged -> resolved).
* ``alert_label`` ack / root cause / note / false positive, with author and time.
* ``alert_event`` hypertable, append-only: everything that happened (threshold, trap, ack, resolve).

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)
JSONB = postgresql.JSONB


def upgrade() -> None:
    op.create_table(
        "alert_rule",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("metric_key", sa.String(64), nullable=False),
        sa.Column("scope_kind", sa.String(8), nullable=False, server_default="global"),
        sa.Column("scope_id", sa.Integer, nullable=False, server_default="0"),
        sa.Column("op", sa.String(12), nullable=False),  # gt | lt | not_healthy
        sa.Column("trigger", sa.Float),
        sa.Column("recover", sa.Float),
        sa.Column("for_s", sa.Integer, nullable=False, server_default="0"),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.Integer),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_alert_rule"),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["app_user.id"],
            name="fk_alert_rule_created_by_app_user",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("scope_kind IN ('global', 'node', 'item')", name="ck_alert_rule_scope"),
        sa.CheckConstraint("op IN ('gt', 'lt', 'not_healthy')", name="ck_alert_rule_op"),
        sa.CheckConstraint(
            "severity IN ('critical', 'warning', 'info')", name="ck_alert_rule_severity"
        ),
    )
    op.create_index("ix_alert_rule_metric", "alert_rule", ["metric_key", "scope_kind", "scope_id"])

    op.create_table(
        "alert",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("dedup_key", sa.String(160), nullable=False),
        sa.Column("source", sa.String(8), nullable=False),  # rule | trap
        sa.Column("rule_key", sa.String(120)),
        sa.Column("node_id", sa.Integer),
        sa.Column("item_id", sa.Integer),  # catalog_item.id (no FK: history outlives the item)
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("state", sa.String(14), nullable=False, server_default="active"),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("detail", JSONB, nullable=False, server_default="{}"),
        sa.Column("value", sa.Float),
        sa.Column("opened_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("acked_at", TS),
        sa.Column("acked_by", sa.String(64)),
        sa.Column("resolved_at", TS),
        sa.Column("resolved_by", sa.String(64)),  # 'auto' or a username
        sa.Column("root_cause", sa.String(300)),
        sa.PrimaryKeyConstraint("id", name="pk_alert"),
        sa.ForeignKeyConstraint(
            ["node_id"], ["node.id"], name="fk_alert_node_id_node", ondelete="SET NULL"
        ),
        sa.CheckConstraint(
            "state IN ('active', 'acknowledged', 'resolved')", name="ck_alert_state"
        ),
        sa.CheckConstraint("severity IN ('critical', 'warning', 'info')", name="ck_alert_severity"),
    )
    # One open alert per dedup key: the rule engine and the trap receiver can never double-open.
    op.create_index(
        "uq_alert_open_dedup",
        "alert",
        ["dedup_key"],
        unique=True,
        postgresql_where=sa.text("state <> 'resolved'"),
    )
    op.create_index("ix_alert_state", "alert", ["state", "severity"])
    op.create_index("ix_alert_node_id", "alert", ["node_id"])
    op.create_index("ix_alert_opened_at", "alert", ["opened_at"])

    op.create_table(
        "alert_label",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("alert_id", sa.Integer, nullable=False),
        sa.Column(
            "kind", sa.String(16), nullable=False
        ),  # ack | root_cause | note | false_positive
        sa.Column("value", sa.String(500), nullable=False, server_default=""),
        sa.Column("author", sa.String(64), nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_alert_label"),
        sa.ForeignKeyConstraint(
            ["alert_id"], ["alert.id"], name="fk_alert_label_alert_id_alert", ondelete="CASCADE"
        ),
    )
    op.create_index("ix_alert_label_alert_id", "alert_label", ["alert_id"])

    op.execute(
        "CREATE TABLE alert_event ("
        " time timestamptz NOT NULL DEFAULT now(),"
        " id bigint GENERATED ALWAYS AS IDENTITY,"
        " alert_id integer,"
        " node_id integer,"
        " kind text NOT NULL,"
        " severity text NOT NULL DEFAULT 'info',"
        " message text NOT NULL,"
        " payload jsonb NOT NULL DEFAULT '{}',"
        " author text)"
    )
    op.execute(
        "SELECT create_hypertable('alert_event', 'time', chunk_time_interval => INTERVAL '7 days')"
    )
    op.execute("CREATE INDEX ix_alert_event_alert ON alert_event (alert_id, time DESC)")
    op.execute("CREATE INDEX ix_alert_event_node ON alert_event (node_id, time DESC)")
    op.execute("CREATE INDEX ix_alert_event_kind ON alert_event (kind, time DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS alert_event")
    op.drop_table("alert_label")
    op.drop_table("alert")
    op.drop_table("alert_rule")
