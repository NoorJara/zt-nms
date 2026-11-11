"""Core: inventory (SNMP credential profiles, sites, nodes).

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "snmp_credential",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("version", sa.String(8), nullable=False),
        sa.Column("username", sa.String(32)),
        sa.Column("security_level", sa.String(16)),
        sa.Column("auth_protocol", sa.String(16)),
        sa.Column("priv_protocol", sa.String(16)),
        sa.Column("context_name", sa.String(32)),
        sa.Column("secret_enc", sa.LargeBinary, nullable=False),
        sa.Column("use_for_traps", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_snmp_credential"),
        sa.UniqueConstraint("name", name="uq_snmp_credential_name"),
        sa.CheckConstraint("version IN ('v2c', 'v3')", name="ck_snmp_credential_version"),
    )
    op.create_table(
        "site",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("region", sa.String(120)),
        sa.Column("lat", sa.Float),
        sa.Column("lon", sa.Float),
        sa.Column("snmp_credential_id", sa.Integer),
        sa.Column("cli_method", sa.String(8)),
        sa.Column("cli_port", sa.Integer),
        sa.Column("attrs", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_site"),
        sa.UniqueConstraint("name", name="uq_site_name"),
        sa.ForeignKeyConstraint(
            ["snmp_credential_id"],
            ["snmp_credential.id"],
            name="fk_site_snmp_credential_id_snmp_credential",
            ondelete="RESTRICT",
        ),
    )
    op.create_table(
        "node",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("origin", sa.String(16), nullable=False, server_default="discovered"),
        sa.Column("verification", sa.String(16), nullable=False, server_default="confirmed"),
        sa.Column("site_id", sa.Integer, nullable=False),
        sa.Column("mgmt_ip", postgresql.INET, nullable=False),
        sa.Column("sys_name", sa.String(255)),
        sa.Column("sys_object_id", sa.String(255)),
        sa.Column("vendor", sa.String(64)),
        sa.Column("family", sa.String(64)),
        sa.Column("model", sa.String(128)),
        sa.Column("os", sa.String(64)),
        sa.Column("os_version", sa.String(64)),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("profile_id", sa.String(64)),
        sa.Column("snmp_credential_id", sa.Integer),
        sa.Column("cli_method", sa.String(8)),
        sa.Column("cli_port", sa.Integer),
        sa.Column("status", sa.String(16), nullable=False, server_default="new"),
        sa.Column("last_error", sa.Text),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("last_discovery_at", TS),
        sa.Column("attrs", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.PrimaryKeyConstraint("id", name="pk_node"),
        sa.UniqueConstraint("mgmt_ip", name="uq_node_mgmt_ip"),
        sa.ForeignKeyConstraint(
            ["site_id"], ["site.id"], name="fk_node_site_id_site", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["snmp_credential_id"],
            ["snmp_credential.id"],
            name="fk_node_snmp_credential_id_snmp_credential",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_node_site_id", "node", ["site_id"])
    op.create_index("ix_node_snmp_credential_id", "node", ["snmp_credential_id"])


def downgrade() -> None:
    op.drop_index("ix_node_snmp_credential_id", table_name="node")
    op.drop_index("ix_node_site_id", table_name="node")
    op.drop_table("node")
    op.drop_table("site")
    op.drop_table("snmp_credential")
