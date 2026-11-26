"""Imports from other monitoring systems (M14): what they monitored, and what zt-nms did with it."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "legacy_import",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("origin", sa.String(8), nullable=False, server_default="file"),
        sa.Column("site_id", sa.Integer, sa.ForeignKey("site.id", ondelete="SET NULL")),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("state", sa.String(12), nullable=False, server_default="saved"),
        sa.Column("applied_at", sa.DateTime(timezone=True)),
        sa.Column("applied_by", sa.String(64)),
        sa.Column("summary", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_table(
        "legacy_host",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "import_id",
            sa.Integer,
            sa.ForeignKey("legacy_import.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("reference", sa.String(160), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("ip", sa.String(45)),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("reason", sa.String(300), nullable=False, server_default=""),
        sa.Column("node_id", sa.Integer, sa.ForeignKey("node.id", ondelete="SET NULL")),
    )
    op.create_table(
        "legacy_item",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "host_id",
            sa.Integer,
            sa.ForeignKey("legacy_host.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False, server_default=""),
        sa.Column("oid", sa.String(256)),
        sa.Column("interval_s", sa.Integer),
        sa.Column("thresholds", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("unsupported_thresholds", sa.Integer, nullable=False, server_default="0"),
        sa.Column("state", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("detail", sa.String(300), nullable=False, server_default=""),
        sa.Column(
            "catalog_item_id", sa.Integer, sa.ForeignKey("catalog_item.id", ondelete="SET NULL")
        ),
    )


def downgrade() -> None:
    op.drop_table("legacy_item")
    op.drop_table("legacy_host")
    op.drop_table("legacy_import")
