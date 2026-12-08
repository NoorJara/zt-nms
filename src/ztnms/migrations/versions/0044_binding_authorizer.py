"""Who authorized each policy binding (ADR-107). Bindings saved before this stay unknown (NULL).

Revision ID: 0044
Revises: 0043
"""

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

TABLE = "monitoring_policy_binding"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("authorized_by", sa.Integer(), nullable=True))
    op.add_column(TABLE, sa.Column("authorized_name", sa.String(64), nullable=True))
    op.add_column(TABLE, sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_mp_binding_authorized_by",
        TABLE,
        "app_user",
        ["authorized_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_mp_binding_authorized_by", TABLE, type_="foreignkey")
    for column in ("authorized_at", "authorized_name", "authorized_by"):
        op.drop_column(TABLE, column)
