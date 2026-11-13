"""Core: staging of an uploaded workbook between upload and preview (M8, ADR-037).

The uploaded FILE is never stored: it is parsed in memory and only its cells (as text) are kept
here, so the operator can map columns. The row is deleted as soon as the preview is built (or after
a few hours if the operator walks away). Only a hash of the file is kept for the audit.

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "import_upload",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("user_id", sa.Integer),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("sheet", sa.String(120), nullable=False),
        sa.Column("columns", postgresql.JSONB, nullable=False),
        sa.Column("rows", postgresql.JSONB, nullable=False),
        sa.Column("row_count", sa.Integer, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_import_upload"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app_user.id"], name="fk_import_upload_user_id", ondelete="SET NULL"
        ),
    )


def downgrade() -> None:
    op.drop_table("import_upload")
