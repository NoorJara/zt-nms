"""Optional full name and e-mail of a user.

Both columns are nullable: existing users keep working and show only their username.

Revision ID: 0052
Revises: 0051
"""

import sqlalchemy as sa
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_user", sa.Column("full_name", sa.String(120), nullable=True))
    op.add_column("app_user", sa.Column("email", sa.String(254), nullable=True))


def downgrade() -> None:
    op.drop_column("app_user", "email")
    op.drop_column("app_user", "full_name")
