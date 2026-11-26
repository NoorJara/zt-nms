"""Operator trap rules (which traps raise an alarm, when) and the receptions each one counted."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "trap_rule",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("family", sa.String(60), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("trap_oid", sa.String(255), nullable=False),
        sa.Column("definition", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("app_user.id", ondelete="SET NULL")),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("activated_at", TS),
        sa.Column("activated_by", sa.String(64)),
    )
    op.create_table(
        "trap_rule_hit",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "rule_id",
            sa.Integer,
            sa.ForeignKey("trap_rule.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # the record in the append-only event log (a hypertable: no foreign key)
        sa.Column("event_id", sa.BigInteger, nullable=False),
        sa.Column("event_time", TS, nullable=False),
        sa.Column("node_id", sa.Integer),
        sa.Column("group_key", sa.String(200), nullable=False, server_default=""),
        # match | recovery | incomplete | below | closed
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("alert_id", sa.Integer, sa.ForeignKey("alert.id", ondelete="SET NULL")),
        # one record of the log counts at most once for a rule
        sa.UniqueConstraint("rule_id", "event_id", name="uq_trap_rule_hit_event"),
    )
    op.create_index(
        "ix_trap_rule_hit_group", "trap_rule_hit", ["rule_id", "group_key", "event_time"]
    )


def downgrade() -> None:
    op.drop_table("trap_rule_hit")
    op.drop_table("trap_rule")
