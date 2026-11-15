"""Core: items the operator defines by hand (an SNMP OID) and the ones defined for an import batch.

* ``catalog_item.origin``: ``discovery`` (found by the discovery, the default) or ``custom``
  (defined by the operator). A custom item goes through the same poller, history and alerts;
  the discovery never marks it as gone.
* ``batch_custom_item``: an item defined on the import preview, for the nodes of that batch. It is
  applied to each node when its discovery ends, and only to the nodes whose catalog does not already
  have the category it is meant to cover (``gap_category``).

Additive; the downgrade drops them (the custom items themselves are removed too).

Revision ID: 0026
Revises: 0025
Create Date: 2026-11-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "catalog_item",
        sa.Column("origin", sa.String(10), nullable=False, server_default="discovery"),
    )
    op.create_check_constraint(
        "ck_catalog_item_origin", "catalog_item", "origin IN ('discovery', 'custom')"
    )
    op.create_table(
        "batch_custom_item",
        sa.Column("id", sa.Integer, autoincrement=True, nullable=False),
        sa.Column("batch", sa.String(64), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("oid", sa.String(255), nullable=False),
        sa.Column("value_type", sa.String(16), nullable=False),
        sa.Column("unit", sa.String(16)),
        sa.Column("interval_s", sa.Integer, nullable=False, server_default="300"),
        sa.Column("gap_category", sa.String(16)),  # the category it covers; empty: every node
        sa.Column("verified", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("verified_value", sa.String(120)),
        sa.Column("created_by", sa.Integer),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("id", name="pk_batch_custom_item"),
        sa.UniqueConstraint("batch", "name", name="uq_batch_custom_item_batch_name"),
    )
    op.create_index("ix_batch_custom_item_batch", "batch_custom_item", ["batch"])


def downgrade() -> None:
    op.drop_table("batch_custom_item")
    op.execute("DELETE FROM catalog_item WHERE origin = 'custom'")
    op.drop_constraint("ck_catalog_item_origin", "catalog_item", type_="check")
    op.drop_column("catalog_item", "origin")
