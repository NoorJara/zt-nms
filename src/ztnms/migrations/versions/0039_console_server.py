"""SAFE console servers and the line of a node (ADR-094). Additive and reversible."""

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "console_server",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(80), nullable=False, unique=True),
        sa.Column("host", sa.String(255), nullable=False),
        sa.Column("method", sa.String(8), nullable=False),
        sa.Column(
            "credential_id",
            sa.Integer,
            sa.ForeignKey("cli_credential.id", ondelete="SET NULL"),
        ),
        sa.Column("note", sa.String(200)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("method in ('ssh', 'telnet')", name="ck_console_server_method"),
    )
    op.add_column(
        "node",
        sa.Column(
            "console_server_id",
            sa.Integer,
            sa.ForeignKey("console_server.id", ondelete="SET NULL"),
        ),
    )
    op.add_column("node", sa.Column("console_port", sa.Integer))
    op.create_index("ix_node_console_server_id", "node", ["console_server_id"])
    op.create_check_constraint(
        "ck_node_console_line",
        "node",
        "(console_server_id is null) = (console_port is null) "
        "and (console_port is null or console_port between 1 and 65535)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_node_console_line", "node", type_="check")
    op.drop_index("ix_node_console_server_id", table_name="node")
    op.drop_column("node", "console_port")
    op.drop_column("node", "console_server_id")
    op.drop_table("console_server")
