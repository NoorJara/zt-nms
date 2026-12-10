"""Outcome of the last CLI connection attempt of a node (ADR-110).

Revision ID: 0046
Revises: 0045
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "node_cli_reach",
        sa.Column(
            "node_id", sa.Integer(), sa.ForeignKey("node.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("stamp", JSONB, nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("node_cli_reach")
