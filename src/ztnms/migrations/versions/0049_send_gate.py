"""A gate for rows that do not exist yet (ADR-111, review of d939461).

Row locks cannot stop an INSERT: a new default port or a new credential list of higher precedence
changed where, or what, a waiting session was about to send. ``cli_send_gate`` stays empty and only
serves as a lock: those writes take it in ROW EXCLUSIVE (compatible among themselves), and the
sender takes it in SHARE for the moment it writes the password. Only ``cli.default_*`` settings go
through it, never the heartbeats and counters that share ``app_setting``.

Revision ID: 0049
Revises: 0048
"""

import sqlalchemy as sa
from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None

FUNCTION = """
CREATE FUNCTION ztnms_enter_send_gate() RETURNS trigger AS $$
BEGIN
  LOCK TABLE cli_send_gate IN ROW EXCLUSIVE MODE;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql
"""

# (trigger, events, table, condition)
TRIGGERS = (
    ("link_send_gate", "INSERT OR UPDATE OR DELETE", "cli_credential_link", ""),
    ("setting_send_gate", "INSERT OR UPDATE", "app_setting", "NEW.key LIKE 'cli.default%'"),
    ("setting_gone_send_gate", "DELETE", "app_setting", "OLD.key LIKE 'cli.default%'"),
)


def upgrade() -> None:
    op.create_table("cli_send_gate", sa.Column("id", sa.Integer(), primary_key=True))
    op.execute(FUNCTION)
    for name, events, table, condition in TRIGGERS:
        when = f"WHEN ({condition}) " if condition else ""
        op.execute(
            f"CREATE TRIGGER {name} BEFORE {events} ON {table} "
            f"FOR EACH ROW {when}EXECUTE FUNCTION ztnms_enter_send_gate()"
        )


def downgrade() -> None:
    # with the services stopped; the order is the writers': setting or list first, gate last
    op.execute(
        "LOCK TABLE app_setting, cli_credential_link, cli_send_gate IN ACCESS EXCLUSIVE MODE"
    )
    for name, _events, table, _condition in TRIGGERS:
        op.execute(f"DROP TRIGGER {name} ON {table}")
    op.execute("DROP FUNCTION ztnms_enter_send_gate()")
    op.drop_table("cli_send_gate")
