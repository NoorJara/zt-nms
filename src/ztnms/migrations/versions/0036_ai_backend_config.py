"""Model backend of the assistant chosen from the web (single row, encrypted API key)."""

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_backend_config",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("backend", sa.String(16), nullable=False, server_default="none"),
        sa.Column("base_url", sa.String(300), nullable=False, server_default=""),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("secret_enc", sa.LargeBinary),
        sa.Column("external_ack_by", sa.String(64)),
        sa.Column("external_ack_at", sa.DateTime(timezone=True)),
        sa.Column("updated_by", sa.String(64)),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("last_test_ok", sa.Boolean),
        sa.Column("last_test_at", sa.DateTime(timezone=True)),
        sa.Column("last_test_error", sa.String(300)),
        sa.CheckConstraint("id = 1", name="ck_ai_backend_config_single"),
    )


def downgrade() -> None:
    op.drop_table("ai_backend_config")
