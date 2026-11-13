"""Core: ``node.display_name``, the name the operator gave the node (M8 follow-up).

Optional text. The discovered ``sys_name`` is still stored as before; the UI shows
``display_name`` first, then ``sys_name``, then the management IP.

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("node", sa.Column("display_name", sa.Text))


def downgrade() -> None:
    op.drop_column("node", "display_name")
