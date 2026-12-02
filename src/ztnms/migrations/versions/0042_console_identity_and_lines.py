"""The expected name of the device behind a node's console line, and the reservation of lines
(ADR-099). Additive and reversible; nothing is filled in."""

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("node", sa.Column("console_expected_name", sa.String(128)))
    op.create_table(
        "console_line",
        sa.Column("line_key", sa.String(300), primary_key=True),
        sa.Column("token", sa.String(32), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),  # active | unconfirmed
        sa.Column("until", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("console_line")
    op.drop_column("node", "console_expected_name")
