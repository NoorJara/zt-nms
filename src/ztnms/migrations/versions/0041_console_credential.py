"""The credential of a node's SAFE access, assigned explicitly (ADR-098).

Additive and reversible. Nothing is filled in: a node with a line and no credential here is not
read by console until an operator assigns one."""

import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

FK = "fk_node_console_credential_id_cli_credential"  # the naming convention of core.db


def upgrade() -> None:
    op.add_column("node", sa.Column("console_credential_id", sa.Integer))
    op.create_foreign_key(
        FK, "node", "cli_credential", ["console_credential_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint(FK, "node", type_="foreignkey")
    op.drop_column("node", "console_credential_id")
