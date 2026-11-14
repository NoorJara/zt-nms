"""Core: external data sources and their cache (M12, ADR-045).

``data_source`` holds the configuration edited from the web (type, URI, user, encrypted secret,
schema map, cache TTL, sync interval, last status). ``data_source_cache`` holds the answers of the
source (TTL cache and periodic snapshot); it is derived data and can be dropped at any time.

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "data_source",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("name", sa.String(80), nullable=False, unique=True),
        sa.Column("uri", sa.String(300), nullable=False),
        sa.Column("username", sa.String(80)),
        sa.Column("secret_enc", sa.LargeBinary()),
        sa.Column("schema_map", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("cache_ttl_s", sa.Integer(), nullable=False, server_default="300"),
        sa.Column("sync_interval_s", sa.Integer(), nullable=False, server_default="21600"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("last_status", sa.String(16), nullable=False, server_default="never"),
        sa.Column("last_error", sa.String(300)),
        sa.Column("last_checked_at", sa.DateTime(timezone=True)),
        sa.Column("last_sync_at", sa.DateTime(timezone=True)),
        sa.Column("last_sync_summary", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("type IN ('neo4j')", name="ck_data_source_type"),
        sa.CheckConstraint("cache_ttl_s BETWEEN 0 AND 86400", name="ck_data_source_ttl"),
        sa.CheckConstraint("sync_interval_s BETWEEN 60 AND 604800", name="ck_data_source_sync"),
    )
    op.create_table(
        "data_source_cache",
        sa.Column(
            "source_id",
            sa.Integer(),
            sa.ForeignKey("data_source.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("key", sa.String(300), primary_key=True),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("origin", sa.String(8), nullable=False, server_default="live"),
    )


def downgrade() -> None:
    op.drop_table("data_source_cache")
    op.drop_table("data_source")
