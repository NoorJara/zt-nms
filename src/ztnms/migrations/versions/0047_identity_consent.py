"""No credential to an unverifiable receiver without an authorization (ADR-111).

Creates ``node_cli_consent`` with the triggers that void an authorization when what it covered
changes, and drops the settings of the removed SSH transition.

Revision ID: 0047
Revises: 0046
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None

NODE_FN = """
CREATE FUNCTION ztnms_void_node_consent() RETURNS trigger AS $$
BEGIN
  IF NEW.mgmt_ip IS DISTINCT FROM OLD.mgmt_ip OR NEW.cli_method IS DISTINCT FROM OLD.cli_method
     OR NEW.cli_port IS DISTINCT FROM OLD.cli_port THEN
    DELETE FROM node_cli_consent WHERE node_id = NEW.id AND kind = 'telnet';
  END IF;
  IF NEW.console_server_id IS DISTINCT FROM OLD.console_server_id
     OR NEW.console_port IS DISTINCT FROM OLD.console_port
     OR NEW.console_credential_id IS DISTINCT FROM OLD.console_credential_id THEN
    DELETE FROM node_cli_consent WHERE node_id = NEW.id AND kind = 'safe';
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql
"""

SERVER_FN = """
CREATE FUNCTION ztnms_void_server_consent() RETURNS trigger AS $$
BEGIN
  IF NEW.host IS DISTINCT FROM OLD.host OR NEW.method IS DISTINCT FROM OLD.method THEN
    DELETE FROM node_cli_consent WHERE kind = 'safe'
      AND node_id IN (SELECT id FROM node WHERE console_server_id = NEW.id);
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql
"""


def upgrade() -> None:
    op.create_table(
        "node_cli_consent",
        sa.Column(
            "node_id", sa.Integer(), sa.ForeignKey("node.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("kind", sa.String(8), primary_key=True),
        sa.Column("binding", JSONB, nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("app_user.id", ondelete="SET NULL")),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.execute(NODE_FN)
    op.execute(
        "CREATE TRIGGER node_consent_void AFTER UPDATE ON node "
        "FOR EACH ROW EXECUTE FUNCTION ztnms_void_node_consent()"
    )
    op.execute(SERVER_FN)
    op.execute(
        "CREATE TRIGGER console_server_consent_void AFTER UPDATE ON console_server "
        "FOR EACH ROW EXECUTE FUNCTION ztnms_void_server_consent()"
    )
    op.execute(
        "DELETE FROM app_setting WHERE key IN "
        "('ssh.hostkey_report_until', 'ssh.hostkey_report_max_node')"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER console_server_consent_void ON console_server")
    op.execute("DROP TRIGGER node_consent_void ON node")
    op.execute("DROP FUNCTION ztnms_void_server_consent()")
    op.execute("DROP FUNCTION ztnms_void_node_consent()")
    op.drop_table("node_cli_consent")
