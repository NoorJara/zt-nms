"""CLI: verified SSH host keys per node (audit #1, ADR-050).

One row per (node, SSH port, fingerprint): ``trusted`` (verified by a trustworthy route),
``pending`` (observed, not verified) or ``revoked`` (replaced by an approved key). Additive.

Revision ID: 0028
Revises: 0027
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "ssh_host_key",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("node_id", sa.Integer, nullable=False),
        sa.Column("port", sa.Integer, nullable=False, server_default="22"),
        sa.Column("key_type", sa.String(40), nullable=False, server_default=""),
        sa.Column("fingerprint", sa.String(80), nullable=False),
        sa.Column("public_key", sa.Text),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("note", sa.String(200)),
        sa.Column("verified_by", sa.Integer),
        sa.Column("verified_at", TS),
        sa.Column("first_seen_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", TS, nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["node_id"], ["node.id"], name="fk_ssh_host_key_node_id_node", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["verified_by"],
            ["app_user.id"],
            name="fk_ssh_host_key_verified_by_app_user",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("node_id", "port", "fingerprint", name="uq_ssh_host_key"),
        sa.CheckConstraint(
            "state IN ('trusted', 'pending', 'revoked')", name="ck_ssh_host_key_state"
        ),
    )
    op.create_index("ix_ssh_host_key_node_id", "ssh_host_key", ["node_id"])
    op.create_index("ix_ssh_host_key_state", "ssh_host_key", ["state"])


def downgrade() -> None:
    op.drop_index("ix_ssh_host_key_state", table_name="ssh_host_key")
    op.drop_index("ix_ssh_host_key_node_id", table_name="ssh_host_key")
    op.drop_table("ssh_host_key")
