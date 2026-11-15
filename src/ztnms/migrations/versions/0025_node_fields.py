"""Core: safe IP, node type and a backup SNMP credential on the node (single-entry stage).

* ``node.safe_ip``: a second IP (the administration/"safe" network). Informational: nothing polls
  or connects to it yet. Not unique.
* ``node.tipo`` + ``node_type``: the kind of equipment (ATN, ACSR, R6K, PE, OTRO), an editable list
  like ``pop_type``. It informs and filters; it defines no template. The node role stays: it is what
  policies use, and a tipo gives its default.
* ``node.snmp_credential_alt_id``: the credential tried when the primary one does not answer.

All additive and nullable; the downgrade drops them.

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TYPES = [("ATN", "ATN", 10), ("ACSR", "ACSR", 20), ("R6K", "R6K (Ericsson serie 6000)", 30),
         ("PE", "PE (Provider Edge)", 40), ("OTRO", "Otro", 90)]  # fmt: skip


def upgrade() -> None:
    op.create_table(
        "node_type",
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("sort", sa.Integer, nullable=False, server_default="100"),
        sa.PrimaryKeyConstraint("code", name="pk_node_type"),
    )
    op.bulk_insert(
        sa.table(
            "node_type",
            sa.column("code", sa.String),
            sa.column("label", sa.String),
            sa.column("sort", sa.Integer),
        ),
        [{"code": c, "label": lb, "sort": s} for c, lb, s in TYPES],
    )
    op.add_column("node", sa.Column("safe_ip", postgresql.INET()))
    op.add_column("node", sa.Column("tipo", sa.String(20)))
    op.add_column("node", sa.Column("snmp_credential_alt_id", sa.Integer()))
    op.create_index("ix_node_safe_ip", "node", ["safe_ip"])
    op.create_foreign_key(
        "fk_node_tipo_node_type", "node", "node_type", ["tipo"], ["code"],
        onupdate="CASCADE", ondelete="RESTRICT",
    )  # fmt: skip
    op.create_foreign_key(
        "fk_node_snmp_credential_alt_id_snmp_credential", "node", "snmp_credential",
        ["snmp_credential_alt_id"], ["id"], ondelete="SET NULL",
    )  # fmt: skip


def downgrade() -> None:
    op.drop_constraint("fk_node_snmp_credential_alt_id_snmp_credential", "node", type_="foreignkey")
    op.drop_constraint("fk_node_tipo_node_type", "node", type_="foreignkey")
    op.drop_index("ix_node_safe_ip", table_name="node")
    op.drop_column("node", "snmp_credential_alt_id")
    op.drop_column("node", "tipo")
    op.drop_column("node", "safe_ip")
    op.drop_table("node_type")
