"""Alerting: a rule layer for an import batch (between global and node).

``alert_rule.scope_kind`` accepts ``lote`` and the new ``scope_value`` holds the batch code (the
batch is text, not a number, so ``scope_id`` cannot carry it). Additive; the downgrade removes the
batch rules.

Revision ID: 0027
Revises: 0026
Create Date: 2026-11-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("alert_rule", sa.Column("scope_value", sa.String(64)))
    op.drop_constraint("ck_alert_rule_scope", "alert_rule", type_="check")
    op.create_check_constraint(
        "ck_alert_rule_scope", "alert_rule", "scope_kind IN ('global', 'lote', 'node', 'item')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM alert_rule WHERE scope_kind = 'lote'")
    op.drop_constraint("ck_alert_rule_scope", "alert_rule", type_="check")
    op.create_check_constraint(
        "ck_alert_rule_scope", "alert_rule", "scope_kind IN ('global', 'node', 'item')"
    )
    op.drop_column("alert_rule", "scope_value")
