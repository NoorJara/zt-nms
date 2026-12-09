"""Core: site types RE/POP/NOC/DATACENTER and editable mnemonic-extraction rules (M8, ADR-040).

* ``pop_type`` gets the types of ADR-040 (kept if they already exist; nothing is removed).
* ``nemonico_rule``: rules that extract a POP mnemonic from a hostname (by vendor/role), as DATA the
  operator edits; the engine is generic (``core/nemonico_rules.py``), nothing is hard-coded.
  Three generic defaults are seeded (access devices: last hostname segment; PE routers: external
  column only). They contain no company data.

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TYPES = [
    ("RE", "Radio Estación (R/E)", 5),
    ("POP", "POP", 6),
    ("NOC", "NOC", 7),
    ("DATACENTER", "Data center", 8),
]
SHAPE = (
    "^[A-Z]{1,6}[0-9]{1,5}$"  # letters then digits: ZZ901, ZZ906, ZZTEST019 (not 'PCS', not 'CC')
)


def upgrade() -> None:
    conn = op.get_bind()
    for code, label, sort in TYPES:
        conn.execute(
            sa.text(
                "INSERT INTO pop_type (code, label, sort) VALUES (:c, :l, :s) "
                "ON CONFLICT (code) DO NOTHING"
            ),
            {"c": code, "l": label, "s": sort},
        )
    op.create_table(
        "nemonico_rule",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("position", sa.Integer, nullable=False, server_default="100"),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("match_vendor", sa.String(64)),  # case-insensitive; empty = any
        sa.Column("match_role", sa.String(32)),  # case-insensitive; empty = any
        sa.Column("strategy", sa.String(16), nullable=False),
        sa.Column("separator", sa.String(4), nullable=False, server_default="-"),
        sa.Column("segment_from_end", sa.Integer, nullable=False, server_default="1"),
        sa.Column("pattern", sa.String(200)),  # regex with a group (?P<pop>...) for 'regex'
        sa.Column("validate_pattern", sa.String(200), nullable=False, server_default=SHAPE),
        sa.Column("notes", sa.String(300)),
        sa.PrimaryKeyConstraint("id", name="pk_nemonico_rule"),
        sa.CheckConstraint(
            "strategy IN ('last_segment', 'regex', 'column_only')", name="ck_nemonico_rule_strategy"
        ),
        sa.CheckConstraint("segment_from_end BETWEEN 1 AND 20", name="ck_nemonico_rule_segment"),
    )
    rules = [
        (10, "Equipos de acceso Ericsson: último segmento del hostname", "Ericsson", None,
         "last_segment", "Hostname tipo CSG-…-<POP>: el POP es el último segmento."),
        (20, "Equipos Huawei de acceso (ATN/ACSR): último segmento del hostname", "Huawei",
         "acceso", "last_segment", "La columna POP del archivo tiene prioridad si viene."),
        (30, "Routers PE Huawei (PE-RAN): solo la columna POP del archivo", "Huawei", "PE",
         "column_only", "El hostname no lleva el POP: viene de una columna externa."),
    ]  # fmt: skip
    for pos, name, vendor, role, strategy, notes in rules:
        conn.execute(
            sa.text(
                "INSERT INTO nemonico_rule "
                "(position, name, match_vendor, match_role, strategy, notes) "
                "VALUES (:p, :n, :v, :r, :s, :t)"
            ),
            {"p": pos, "n": name, "v": vendor, "r": role, "s": strategy, "t": notes},
        )


def downgrade() -> None:
    op.drop_table("nemonico_rule")
    # the four types are not removed: sites may already use them (the list is editable data)
