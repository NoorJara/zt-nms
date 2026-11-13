# ruff: noqa: S608  (the SQL is built only from constants of this file, never from user input)
"""Core: reusable CLI credential pool with ordered fallback (M5b, ADR-034).

A node, a site or the default point to an ORDERED list of named credential sets; the CLI engine
tries them in order when authentication fails. Replaces the single ``cli_credential_id`` columns
(their data is moved to position 0 of the new links).

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFAULT_KEY = "cli.default_credential_id"


def upgrade() -> None:
    op.create_table(
        "cli_credential_link",
        sa.Column("id", sa.Integer, nullable=False),
        sa.Column("scope", sa.String(8), nullable=False),  # node | site | default
        sa.Column("scope_id", sa.Integer, nullable=False, server_default="0"),  # 0 for default
        sa.Column("credential_id", sa.Integer, nullable=False),
        sa.Column("position", sa.Integer, nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("id", name="pk_cli_credential_link"),
        sa.ForeignKeyConstraint(
            ["credential_id"],
            ["cli_credential.id"],
            name="fk_cli_credential_link_credential_id_cli_credential",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("scope", "scope_id", "credential_id", name="uq_cli_credential_link"),
        sa.CheckConstraint(
            "scope IN ('node', 'site', 'default')", name="ck_cli_credential_link_scope"
        ),
    )
    op.create_index("ix_cli_credential_link_scope", "cli_credential_link", ["scope", "scope_id"])
    op.execute(
        "INSERT INTO cli_credential_link (scope, scope_id, credential_id, position) "
        "SELECT 'node', id, cli_credential_id, 0 FROM node WHERE cli_credential_id IS NOT NULL"
    )
    op.execute(
        "INSERT INTO cli_credential_link (scope, scope_id, credential_id, position) "
        "SELECT 'site', id, cli_credential_id, 0 FROM site WHERE cli_credential_id IS NOT NULL"
    )
    op.execute(
        "INSERT INTO cli_credential_link (scope, scope_id, credential_id, position) "
        f"SELECT 'default', 0, (value::text)::int, 0 FROM app_setting WHERE key = '{DEFAULT_KEY}' "
        "AND value IS NOT NULL AND value::text ~ '^[0-9]+$' "
        "AND EXISTS (SELECT 1 FROM cli_credential c WHERE c.id = (value::text)::int)"
    )
    op.execute(f"DELETE FROM app_setting WHERE key = '{DEFAULT_KEY}'")
    op.drop_index("ix_node_cli_credential_id", table_name="node")
    for table in ("node", "site"):
        op.drop_constraint(
            f"fk_{table}_cli_credential_id_cli_credential", table, type_="foreignkey"
        )
        op.drop_column(table, "cli_credential_id")


def downgrade() -> None:
    for table in ("site", "node"):
        op.add_column(table, sa.Column("cli_credential_id", sa.Integer))
        op.create_foreign_key(
            f"fk_{table}_cli_credential_id_cli_credential",
            table,
            "cli_credential",
            ["cli_credential_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.execute(
            f"UPDATE {table} t SET cli_credential_id = l.credential_id FROM cli_credential_link l "
            f"WHERE l.scope = '{table}' AND l.scope_id = t.id AND l.position = 0"
        )
    op.create_index("ix_node_cli_credential_id", "node", ["cli_credential_id"])
    op.execute(
        "INSERT INTO app_setting (key, value, description, updated_at) "
        f"SELECT '{DEFAULT_KEY}', to_jsonb(credential_id), 'CLI: valor por defecto', now() "
        "FROM cli_credential_link WHERE scope = 'default' AND position = 0 "
        "ON CONFLICT (key) DO NOTHING"
    )
    op.drop_table("cli_credential_link")
