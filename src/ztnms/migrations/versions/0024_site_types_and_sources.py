"""Core: only SITE types in ``pop_type``, and data sources of any type (M12 follow-up, ADR-046/047).

* ``pop_type``: the types seeded in 0014 named an equipment role (core, aggregation, RAN 4G/5G,
  transport, access), which the node already carries as its role; the site types of ADR-040 (R/E,
  POP, NOC, data center) stay. A type is removed only if no POP uses it, so no data is lost.
* ``data_source.type`` was limited by a CHECK to ``neo4j``; the list of types now lives in the code
  (``datasources.registry``), so a new source type needs no migration.

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK = "ck_data_source_ck_data_source_type"
ROLE_TYPES = [
    ("CORE", "Core", 10),
    ("AGREGACION", "Agregación", 20),
    ("RAN-4G", "RAN 4G", 30),
    ("RAN-5G", "RAN 5G", 40),
    ("TRANSPORTE", "Transporte", 50),
    ("ACCESO", "Acceso", 60),
]


def upgrade() -> None:
    op.execute(f"ALTER TABLE data_source DROP CONSTRAINT IF EXISTS {CHECK}")
    conn = op.get_bind()
    for code, _label, _sort in ROLE_TYPES:
        conn.execute(
            sa.text(
                "DELETE FROM pop_type WHERE code = :c "
                "AND NOT EXISTS (SELECT 1 FROM site WHERE site.tipo = pop_type.code)"
            ),
            {"c": code},
        )


def downgrade() -> None:
    conn = op.get_bind()
    for code, label, sort in ROLE_TYPES:
        conn.execute(
            sa.text(
                "INSERT INTO pop_type (code, label, sort) VALUES (:c, :l, :s) "
                "ON CONFLICT (code) DO NOTHING"
            ),
            {"c": code, "l": label, "s": sort},
        )
    op.execute(f"ALTER TABLE data_source ADD CONSTRAINT {CHECK} CHECK (type IN ('neo4j'))")
