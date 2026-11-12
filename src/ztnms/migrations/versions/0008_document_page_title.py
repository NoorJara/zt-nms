"""Core: section title per document page (topics of compiled HTML help, .chm; commit 9 of M3).

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("document_page", sa.Column("title", sa.String(500)))


def downgrade() -> None:
    op.drop_column("document_page", "title")
