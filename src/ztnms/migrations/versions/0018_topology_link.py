"""Core: topology links inferred from interface descriptions (M8, ADR-041).

``topology_link`` holds links that are NOT learned from LLDP (kind ``descriptor`` today): an
interface whose alias/description names a known POP's mnemonic. They are derived data (recomputed,
never the source of truth), carry a ``confidence`` below LLDP's and keep the text they were inferred
from as ``evidence``.

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "topology_link",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("node_id", sa.Integer, nullable=False),
        sa.Column("local_if", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False, server_default="descriptor"),
        sa.Column("remote_site_id", sa.Integer, nullable=False),
        sa.Column("remote_node_id", sa.Integer),  # only when the POP has a single node
        sa.Column("source_field", sa.String(8), nullable=False),  # alias | descr
        sa.Column("evidence", sa.String(255), nullable=False),
        sa.Column("matched", sa.String(20), nullable=False),  # the mnemonic found
        sa.Column("confidence", sa.Float, nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_topology_link"),
        sa.ForeignKeyConstraint(
            ["node_id"], ["node.id"], name="fk_topology_link_node_id", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["remote_site_id"], ["site.id"], name="fk_topology_link_remote_site", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["remote_node_id"],
            ["node.id"],
            name="fk_topology_link_remote_node",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "node_id", "local_if", "remote_site_id", "kind", name="uq_topology_link"
        ),
        sa.CheckConstraint("kind IN ('descriptor')", name="ck_topology_link_kind"),
        sa.CheckConstraint("source_field IN ('alias', 'descr')", name="ck_topology_link_field"),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence < 1", name="ck_topology_link_confidence"
        ),
    )
    op.create_index("ix_topology_link_node_id", "topology_link", ["node_id"])
    op.create_index("ix_topology_link_remote_site_id", "topology_link", ["remote_site_id"])


def downgrade() -> None:
    op.drop_table("topology_link")
