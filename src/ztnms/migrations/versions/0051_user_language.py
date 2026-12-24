"""The interface language a user chose.

A nullable column: without a choice the browser's language (or Spanish) applies, so existing users
see no change. Adding a language later needs no migration.

Revision ID: 0051
Revises: 0050
"""

import sqlalchemy as sa
from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_user", sa.Column("language", sa.String(8), nullable=True))


def downgrade() -> None:
    op.drop_column("app_user", "language")
