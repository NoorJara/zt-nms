"""Core: topology links of kind ``transport`` (M11, ADR-044).

``topology_link.kind`` accepted only ``descriptor``. A link whose local interface is a radio port
(its node has ``transport_radio`` catalog items for it) is now stored with kind ``transport`` so the
graph draws it as the transport layer. The data is derived (recomputed from interface text), so the
downgrade just drops those rows.

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The name as the database stores it (naming convention ck_<table>_<name> applied to 0018's name).
CHECK = "ck_topology_link_ck_topology_link_kind"


def upgrade() -> None:
    op.execute(f"ALTER TABLE topology_link DROP CONSTRAINT {CHECK}")
    op.execute(
        f"ALTER TABLE topology_link ADD CONSTRAINT {CHECK} "
        "CHECK (kind IN ('descriptor', 'transport'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM topology_link WHERE kind = 'transport'")
    op.execute(f"ALTER TABLE topology_link DROP CONSTRAINT {CHECK}")
    op.execute(f"ALTER TABLE topology_link ADD CONSTRAINT {CHECK} CHECK (kind IN ('descriptor'))")
