"""Core: CLI credentials, LLDP neighbours (by CLI), node reachability and events (M5, ADR-033).

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)


def _fk(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=f"fk_{table}_{column}_{target}", ondelete=ondelete
    )


def upgrade() -> None:
    op.create_table(
        "cli_credential",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("secret_enc", sa.LargeBinary, nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_cli_credential"),
        sa.UniqueConstraint("name", name="uq_cli_credential_name"),
    )
    for table in ("site", "node"):
        op.add_column(table, sa.Column("cli_credential_id", sa.Integer))
        op.create_foreign_key(
            f"fk_{table}_cli_credential_id_cli_credential",
            table,
            "cli_credential",
            ["cli_credential_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    op.create_index("ix_node_cli_credential_id", "node", ["cli_credential_id"])

    op.add_column(
        "node", sa.Column("mon_status", sa.String(16), nullable=False, server_default="unmonitored")
    )
    op.add_column("node", sa.Column("mon_status_at", TS))
    op.add_column("node", sa.Column("mon_last_ok_at", TS))
    op.add_column("node", sa.Column("mon_uptime_ticks", sa.BigInteger))
    op.add_column(
        "node", sa.Column("mon_fail_count", sa.Integer, nullable=False, server_default="0")
    )
    op.add_column("node", sa.Column("mon_detail", sa.Text))
    op.create_index("ix_node_mon_status", "node", ["mon_status"])

    op.create_table(
        "lldp_neighbor",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("node_id", sa.Integer, nullable=False),
        sa.Column("local_if", sa.String(128), nullable=False),
        sa.Column("remote_chassis_id", sa.String(128), nullable=False),
        sa.Column("remote_port_id", sa.String(255), nullable=False),
        sa.Column("remote_port_desc", sa.String(255)),
        sa.Column("remote_if", sa.String(255), nullable=False),
        sa.Column("remote_sys_name", sa.String(255)),
        sa.Column("remote_mgmt_ip", postgresql.INET),
        sa.Column("remote_node_id", sa.Integer),
        sa.Column("state", sa.String(8), nullable=False, server_default="active"),
        sa.Column("misses", sa.Integer, nullable=False, server_default="0"),
        sa.Column("first_seen_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("raw", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.PrimaryKeyConstraint("id", name="pk_lldp_neighbor"),
        _fk("lldp_neighbor", "node_id", "node", "CASCADE"),
        _fk("lldp_neighbor", "remote_node_id", "node", "SET NULL"),
        sa.UniqueConstraint(
            "node_id", "local_if", "remote_chassis_id", "remote_port_id", name="uq_lldp_neighbor"
        ),
    )
    op.create_index("ix_lldp_neighbor_node_id", "lldp_neighbor", ["node_id"])
    op.create_index("ix_lldp_neighbor_remote_node_id", "lldp_neighbor", ["remote_node_id"])

    op.create_table(
        "event",
        sa.Column("id", sa.BigInteger, nullable=False),
        sa.Column("at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False, server_default="info"),
        sa.Column("node_id", sa.Integer),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("data", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.PrimaryKeyConstraint("id", name="pk_event"),
        _fk("event", "node_id", "node", "SET NULL"),
    )
    op.create_index("ix_event_at", "event", ["at"])
    op.create_index("ix_event_kind", "event", ["kind"])


def downgrade() -> None:
    op.drop_table("event")
    op.drop_table("lldp_neighbor")
    op.drop_index("ix_node_mon_status", table_name="node")
    for col in (
        "mon_detail",
        "mon_fail_count",
        "mon_uptime_ticks",
        "mon_last_ok_at",
        "mon_status_at",
        "mon_status",
    ):
        op.drop_column("node", col)
    op.drop_index("ix_node_cli_credential_id", table_name="node")
    for table in ("node", "site"):
        op.drop_constraint(
            f"fk_{table}_cli_credential_id_cli_credential", table, type_="foreignkey"
        )
        op.drop_column(table, "cli_credential_id")
    op.drop_table("cli_credential")
