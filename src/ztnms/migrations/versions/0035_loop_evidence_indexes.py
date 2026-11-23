"""Bound lookups of recorded L2 signals and active incidents."""

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE INDEX ix_alert_event_loop_scope
            ON alert_event ((payload->'loop'->>'scope'), time DESC, id DESC)
            WHERE kind = 'trap' AND payload ? 'loop'
    """)
    op.execute("""
        CREATE INDEX ix_alert_loop_scope
            ON alert ((detail->>'loop_scope'), last_seen_at DESC, id DESC)
            WHERE rule_key = 'l2-correlation-v1'
    """)
    op.execute("""
        CREATE INDEX ix_alert_loop_due
            ON alert (last_seen_at)
            WHERE rule_key = 'l2-correlation-v1' AND state <> 'resolved'
    """)


def downgrade() -> None:
    op.execute("DROP INDEX ix_alert_loop_due")
    op.execute("DROP INDEX ix_alert_loop_scope")
    op.execute("DROP INDEX ix_alert_event_loop_scope")
