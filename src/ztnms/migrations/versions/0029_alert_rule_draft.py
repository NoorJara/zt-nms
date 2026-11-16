"""Alerting: batch thresholds are drafts until the import is confirmed, and one per slot (audit #8).

``alert_rule.draft``: a rule created on the import preview does not take effect (the evaluator
ignores drafts) until the operator confirms the import; discarding the import deletes its drafts.
A unique index keeps ONE batch rule per batch, metric, severity and operator (older duplicates are
reduced to the newest one first). Additive; reversible.

Revision ID: 0029
Revises: 0028
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "alert_rule", sa.Column("draft", sa.Boolean, nullable=False, server_default=sa.false())
    )
    # keep the newest of any duplicated batch rule (same batch, metric, severity and operator)
    op.execute(
        """
        DELETE FROM alert_rule r
        WHERE r.scope_kind = 'lote' AND r.id < (
            SELECT max(o.id) FROM alert_rule o
            WHERE o.scope_kind = 'lote' AND o.scope_value = r.scope_value
              AND o.metric_key = r.metric_key AND o.severity = r.severity AND o.op = r.op)
        """
    )
    op.create_index(
        "uq_alert_rule_batch_slot",
        "alert_rule",
        ["scope_value", "metric_key", "severity", "op"],
        unique=True,
        postgresql_where=sa.text("scope_kind = 'lote'"),
    )


def downgrade() -> None:
    op.drop_index("uq_alert_rule_batch_slot", table_name="alert_rule")
    op.drop_column("alert_rule", "draft")
