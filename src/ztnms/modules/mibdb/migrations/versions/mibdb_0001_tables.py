"""mibdb: compiled MIB modules, objects, notifications, imported sources and import requests.

Revision ID: mibdb_0001
Revises:
Create Date: 2026-11-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "mibdb_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = ("mibdb",)
depends_on: str | Sequence[str] | None = "0002"

TS = sa.DateTime(timezone=True)
J = postgresql.JSONB


def upgrade() -> None:
    op.create_table(
        "mib_module",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("missing", J, server_default="[]", nullable=False),
        sa.Column("source_sha256", sa.String(64)),
        sa.Column("last_updated", sa.String(32)),
        sa.Column("organization", sa.Text),
        sa.Column("objects", sa.Integer, server_default="0", nullable=False),
        sa.Column("compiled_at", TS, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_mib_module"),
        sa.UniqueConstraint("name", name="uq_mib_module_name"),
    )
    op.create_table(
        "mib_object",
        sa.Column("id", sa.BigInteger, nullable=False),
        sa.Column("module_id", sa.Integer, nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("oid", sa.String(255)),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("nodetype", sa.String(16)),
        sa.Column("syntax_type", sa.String(128)),
        sa.Column("syntax_module", sa.String(128)),
        sa.Column("base_type", sa.String(32)),
        sa.Column("access", sa.String(32)),
        sa.Column("units", sa.String(64)),
        sa.Column("status", sa.String(16)),
        sa.Column("display_hint", sa.String(64)),
        sa.Column("enum_values", J),
        sa.Column("index_cols", J),
        sa.Column("augments", sa.String(260)),
        sa.Column("description", sa.Text),
        sa.PrimaryKeyConstraint("id", name="pk_mib_object"),
        sa.ForeignKeyConstraint(
            ["module_id"], ["mib_module.id"], name="fk_mib_object_module_id_mib_module",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("module_id", "name", name="uq_mib_object_module_name"),
    )  # fmt: skip
    op.create_index("ix_mib_object_oid", "mib_object", ["oid"])
    op.create_table(
        "mib_notification",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("module_id", sa.Integer, nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("oid", sa.String(255), nullable=False),
        sa.Column("objects", J, server_default="[]", nullable=False),
        sa.Column("description", sa.Text),
        sa.PrimaryKeyConstraint("id", name="pk_mib_notification"),
        sa.ForeignKeyConstraint(
            ["module_id"], ["mib_module.id"], name="fk_mib_notification_module_id_mib_module",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("module_id", "name", name="uq_mib_notification_module_name"),
    )  # fmt: skip
    op.create_index("ix_mib_notification_oid", "mib_notification", ["oid"])
    op.create_table(
        "mib_import",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("label", sa.String(512), nullable=False),
        sa.Column("payload", sa.LargeBinary),
        sa.Column("requested_by", sa.Integer),
        sa.Column("requested_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", TS),
        sa.Column("finished_at", TS),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("summary", J, server_default="{}", nullable=False),
        sa.Column("error", sa.Text),
        sa.PrimaryKeyConstraint("id", name="pk_mib_import"),
        sa.ForeignKeyConstraint(
            ["requested_by"], ["app_user.id"], name="fk_mib_import_requested_by_app_user",
            ondelete="SET NULL",
        ),
    )  # fmt: skip
    op.create_table(
        "mib_source",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("module_name", sa.String(128), nullable=False),
        sa.Column("filename", sa.String(512), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("import_id", sa.Integer),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error", sa.Text),
        sa.Column("missing", J, server_default="[]", nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_mib_source"),
        sa.UniqueConstraint("module_name", name="uq_mib_source_module_name"),
        sa.ForeignKeyConstraint(
            ["import_id"], ["mib_import.id"], name="fk_mib_source_import_id_mib_import",
            ondelete="SET NULL",
        ),
    )  # fmt: skip
    op.create_index("ix_mib_source_import_id", "mib_source", ["import_id"])


def downgrade() -> None:
    op.drop_table("mib_source")
    op.drop_table("mib_import")
    op.drop_table("mib_notification")
    op.drop_table("mib_object")
    op.drop_table("mib_module")
