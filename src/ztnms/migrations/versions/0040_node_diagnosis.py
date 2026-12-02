"""Node diagnoses: what was tried, by which route and what it showed (ADR-095).

Additive and reversible."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)
FK = "fk_node_console_server_id_console_server"  # the naming convention of core.db


def upgrade() -> None:
    # a console server with lines must not vanish: «SET NULL» would leave a port with no server
    op.drop_constraint(FK, "node", type_="foreignkey")
    op.create_foreign_key(
        FK, "node", "console_server", ["console_server_id"], ["id"],
        ondelete="RESTRICT",
    )  # fmt: skip
    op.create_table(
        "node_diagnosis",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "node_id", sa.Integer, sa.ForeignKey("node.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("alert_id", sa.Integer, sa.ForeignKey("alert.id", ondelete="CASCADE")),
        sa.Column("origin", sa.String(8), nullable=False),
        sa.Column("goal", sa.String(16), nullable=False, server_default="full"),
        sa.Column("trigger", sa.String(8)),
        sa.Column("trigger_detail", sa.String(200)),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", TS),
        sa.Column("finished_at", TS),
        sa.Column("attempts", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("checks", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("reached_by", sa.String(16)),
        sa.Column("node_state", sa.String(16)),
        sa.Column("conclusion", sa.Text),
        sa.CheckConstraint("origin in ('alarm', 'chat', 'api')", name="ck_node_diagnosis_origin"),
        sa.CheckConstraint(
            "status in ('pending', 'running', 'done', 'failed')", name="ck_node_diagnosis_status"
        ),
    )
    op.create_index("ix_node_diagnosis_node_id", "node_diagnosis", ["node_id"])
    op.create_index("ix_node_diagnosis_status", "node_diagnosis", ["status"])
    # one automatic diagnosis per alarm episode (a re-evaluation or a worker retry adds none)
    op.create_index(
        "uq_node_diagnosis_alert",
        "node_diagnosis",
        ["alert_id"],
        unique=True,
        postgresql_where=sa.text("alert_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("node_diagnosis")
    op.drop_constraint(FK, "node", type_="foreignkey")
    op.create_foreign_key(
        FK, "node", "console_server", ["console_server_id"], ["id"],
        ondelete="SET NULL",
    )  # fmt: skip
