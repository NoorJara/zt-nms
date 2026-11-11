"""about: version history table.

Revision ID: about_0001
Revises:
Create Date: 2026-11-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "about_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = ("about",)
depends_on: str | Sequence[str] | None = "0002"


def upgrade() -> None:
    op.create_table(
        "about_version_seen",
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("version", name="pk_about_version_seen"),
    )


def downgrade() -> None:
    op.drop_table("about_version_seen")
