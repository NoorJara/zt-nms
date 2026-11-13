"""Core: POP fields on ``site`` (M8, ADR-037). Additive: no table or column is renamed or dropped.

* ``site.nemonico``  unique code of the physical site (POP), ``[A-Z0-9_-]``, max 20, nullable.
  Existing sites get a PROVISIONAL one derived from their name (collisions get ``-<id>``).
* ``site.tipo``      POP type, a code of ``pop_type`` (editable list seeded with the usual types).
* ``site.direccion`` / ``comuna`` / ``region`` (region already existed: it is widened, never cut).
* CHECKs for latitude/longitude ranges; out-of-range values found on existing rows are moved to
  ``attrs`` (``lat_invalid`` / ``lon_invalid``) instead of being lost.

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-13
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POP_TYPES = [
    ("CORE", "Core", 10),
    ("AGREGACION", "Agregación", 20),
    ("RAN-4G", "RAN 4G", 30),
    ("RAN-5G", "RAN 5G", 40),
    ("TRANSPORTE", "Transporte", 50),
    ("ACCESO", "Acceso", 60),
]
_BAD = re.compile(r"[^A-Z0-9_-]")


def _provisional(name: str, site_id: int, taken: set[str]) -> str:
    base = _BAD.sub("", name.upper())[:20] or f"POP-{site_id}"
    if base not in taken:
        return base
    return f"{base[: 20 - len(str(site_id)) - 1]}-{site_id}"


def upgrade() -> None:
    op.create_table(
        "pop_type",
        sa.Column("code", sa.String(50), nullable=False),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("sort", sa.Integer, nullable=False, server_default="100"),
        sa.PrimaryKeyConstraint("code", name="pk_pop_type"),
    )
    op.bulk_insert(
        sa.table(
            "pop_type",
            sa.column("code", sa.String),
            sa.column("label", sa.String),
            sa.column("sort", sa.Integer),
        ),
        [{"code": c, "label": lb, "sort": s} for c, lb, s in POP_TYPES],
    )
    op.add_column("site", sa.Column("nemonico", sa.String(20)))
    op.add_column("site", sa.Column("tipo", sa.String(50)))
    op.add_column("site", sa.Column("direccion", sa.String(300)))
    op.add_column("site", sa.Column("comuna", sa.String(100)))
    op.alter_column("site", "region", type_=sa.String(120), existing_type=sa.String(120))
    conn = op.get_bind()
    taken: set[str] = set()
    for site_id, name in conn.execute(sa.text("SELECT id, name FROM site ORDER BY id")).all():
        code = _provisional(name, site_id, taken)
        taken.add(code)
        conn.execute(
            sa.text(
                "UPDATE site SET nemonico = :c, attrs = attrs || CAST(:a AS jsonb) WHERE id = :i"
            ),
            {"c": code, "i": site_id, "a": '{"nemonico_provisional": true}'},
        )
    conn.execute(
        sa.text(
            "UPDATE site SET attrs = attrs || jsonb_build_object('lat_invalid', lat), lat = NULL "
            "WHERE lat IS NOT NULL AND (lat < -90 OR lat > 90)"
        )
    )
    conn.execute(
        sa.text(
            "UPDATE site SET attrs = attrs || jsonb_build_object('lon_invalid', lon), lon = NULL "
            "WHERE lon IS NOT NULL AND (lon < -180 OR lon > 180)"
        )
    )
    op.create_unique_constraint("uq_site_nemonico", "site", ["nemonico"])
    op.create_check_constraint(
        "ck_site_nemonico_format", "site", "nemonico IS NULL OR nemonico ~ '^[A-Z0-9_-]{1,20}$'"
    )
    op.create_check_constraint("ck_site_lat_range", "site", "lat IS NULL OR lat BETWEEN -90 AND 90")
    op.create_check_constraint(
        "ck_site_lon_range", "site", "lon IS NULL OR lon BETWEEN -180 AND 180"
    )
    op.create_foreign_key(
        "fk_site_tipo_pop_type", "site", "pop_type", ["tipo"], ["code"],
        onupdate="CASCADE", ondelete="RESTRICT",
    )  # fmt: skip


def downgrade() -> None:
    op.drop_constraint("fk_site_tipo_pop_type", "site", type_="foreignkey")
    op.drop_constraint("ck_site_lon_range", "site", type_="check")
    op.drop_constraint("ck_site_lat_range", "site", type_="check")
    op.drop_constraint("ck_site_nemonico_format", "site", type_="check")
    op.drop_constraint("uq_site_nemonico", "site", type_="unique")
    for col in ("comuna", "direccion", "tipo", "nemonico"):
        op.drop_column("site", col)
    op.drop_table("pop_type")
