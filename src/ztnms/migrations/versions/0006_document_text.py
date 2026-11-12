"""Core: document applicability metadata, extraction status and per-page text (M3, ADR-020).

Documents uploaded by earlier versions get extract_status 'pending' and are processed by the worker
after the update.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for column in (
        sa.Column("vendor", sa.String(64)),
        sa.Column("family", sa.String(64)),
        sa.Column("model", sa.String(128)),
        sa.Column("sw_version", sa.String(64)),
        sa.Column("doc_type", sa.String(24), server_default="other", nullable=False),
        sa.Column("language", sa.String(8), server_default="auto", nullable=False),
        sa.Column("extract_status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("extract_error", sa.Text),
        sa.Column("pages", sa.Integer),
        sa.Column("ocr_pages", sa.Integer),
        sa.Column("extracted_at", sa.DateTime(timezone=True)),
    ):
        op.add_column("document", column)
    op.create_index("ix_document_extract_status", "document", ["extract_status"])
    op.create_table(
        "document_page",
        sa.Column("id", sa.BigInteger, nullable=False),
        sa.Column("document_id", sa.Integer, nullable=False),
        sa.Column("page_no", sa.Integer, nullable=False),
        sa.Column("label", sa.String(32)),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("ocr", sa.Boolean, server_default="false", nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_document_page"),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["document.id"],
            name="fk_document_page_document_id_document",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("document_id", "page_no", name="uq_document_page_doc_page"),
    )


def downgrade() -> None:
    op.drop_table("document_page")
    op.drop_index("ix_document_extract_status", table_name="document")
    for name in ("extracted_at", "ocr_pages", "pages", "extract_error", "extract_status",
                 "language", "doc_type", "sw_version", "model", "family", "vendor"):  # fmt: skip
        op.drop_column("document", name)
