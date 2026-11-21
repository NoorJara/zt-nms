"""Preserve the poll schedule independently of reading completion timestamps."""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("monitored_item", sa.Column("poll_slot_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("monitored_item", "poll_slot_at")
