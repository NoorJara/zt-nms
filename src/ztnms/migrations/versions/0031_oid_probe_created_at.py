"""oid_probe.created_at is NOT NULL with a default (follow-up of 0030, ADR-065).

The first form of 0030 created ``oid_probe.created_at`` as a NULLABLE column; the model and the
final 0030 say NOT NULL with ``now()`` as default. Databases that ran the first form (development
and test databases of the version that introduced the OID probe) are brought to the final schema:
rows without a date get the first date the row itself records (``started_at``, ``finished_at``,
``activated_at``) and, failing that, now; then the column becomes NOT NULL with its default.
Idempotent: a database that already has the final 0030 is left as it is. Not reversible in any
useful way (the previous state was the defect): the downgrade does nothing.

Revision ID: 0031
Revises: 0030
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    nullable = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'oid_probe' "
                "AND column_name = 'created_at'"
            )
        )
        .scalar()
    )
    if nullable == "YES":  # a database that ran the first form of 0030
        op.execute(
            "UPDATE oid_probe SET created_at = "
            "COALESCE(started_at, finished_at, activated_at, now()) WHERE created_at IS NULL"
        )
        op.alter_column(
            "oid_probe",
            "created_at",
            existing_type=sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        )


def downgrade() -> None:
    """Nothing to undo: the schema 0030 describes is valid with or without this correction."""
