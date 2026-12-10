"""Authorizations are voided by EVERY change of what they cover, inherited values included
(ADR-111, review of ca0d3c2).

``node_cli_consent`` gets a revision that only grows: a change (even one that is later undone) or a
revocation bumps it and clears the authorization, so a screen loaded before cannot grant it again.
New triggers cover the site, the default settings and the credential lists. Existing
authorizations did not bind the credentials: they are dropped.

Revision ID: 0048
Revises: 0047
"""

import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

VOID = """
CREATE FUNCTION ztnms_void_consent(p_ids integer[], p_kind text) RETURNS void AS $$
  INSERT INTO node_cli_consent (node_id, kind, rev, binding, user_id, username, at)
  SELECT n.id, p_kind, 1, NULL, NULL, NULL, NULL FROM node n WHERE n.id = ANY(p_ids) ORDER BY n.id
  ON CONFLICT (node_id, kind) DO UPDATE SET
    rev = node_cli_consent.rev + 1, binding = NULL, user_id = NULL, username = NULL, at = NULL
$$ LANGUAGE sql
"""

NODE_FN = """
CREATE OR REPLACE FUNCTION ztnms_void_node_consent() RETURNS trigger AS $$
BEGIN
  IF NEW.mgmt_ip IS DISTINCT FROM OLD.mgmt_ip OR NEW.cli_method IS DISTINCT FROM OLD.cli_method
     OR NEW.cli_port IS DISTINCT FROM OLD.cli_port OR NEW.site_id IS DISTINCT FROM OLD.site_id THEN
    PERFORM ztnms_void_consent(ARRAY[NEW.id], 'telnet');
  END IF;
  IF NEW.console_server_id IS DISTINCT FROM OLD.console_server_id
     OR NEW.console_port IS DISTINCT FROM OLD.console_port
     OR NEW.console_credential_id IS DISTINCT FROM OLD.console_credential_id THEN
    PERFORM ztnms_void_consent(ARRAY[NEW.id], 'safe');
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql
"""

SERVER_FN = """
CREATE OR REPLACE FUNCTION ztnms_void_server_consent() RETURNS trigger AS $$
BEGIN
  IF NEW.host IS DISTINCT FROM OLD.host OR NEW.method IS DISTINCT FROM OLD.method THEN
    PERFORM ztnms_void_consent(
      ARRAY(SELECT id FROM node WHERE console_server_id = NEW.id), 'safe');
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql
"""

SITE_FN = """
CREATE FUNCTION ztnms_void_site_consent() RETURNS trigger AS $$
BEGIN
  PERFORM ztnms_void_consent(ARRAY(
    SELECT id FROM node WHERE site_id = NEW.id
      AND ((NEW.cli_method IS DISTINCT FROM OLD.cli_method AND cli_method IS NULL)
        OR (NEW.cli_port IS DISTINCT FROM OLD.cli_port AND cli_port IS NULL))), 'telnet');
  RETURN NEW;
END $$ LANGUAGE plpgsql
"""

# a default only matters to the nodes where neither the node nor its site says otherwise
SETTING_FN = """
CREATE FUNCTION ztnms_void_default_consent() RETURNS trigger AS $$
DECLARE
  k text; before jsonb := 'null'; after jsonb := 'null';
BEGIN
  IF TG_OP <> 'INSERT' THEN k := OLD.key; before := COALESCE(to_jsonb(OLD.value), 'null'); END IF;
  IF TG_OP <> 'DELETE' THEN k := NEW.key; after := COALESCE(to_jsonb(NEW.value), 'null'); END IF;
  IF before = after THEN RETURN NULL; END IF;
  IF k = 'cli.default_method' THEN
    PERFORM ztnms_void_consent(ARRAY(
      SELECT n.id FROM node n LEFT JOIN site s ON s.id = n.site_id
      WHERE n.cli_method IS NULL AND s.cli_method IS NULL), 'telnet');
  ELSIF k = 'cli.default_port_telnet' THEN
    PERFORM ztnms_void_consent(ARRAY(
      SELECT n.id FROM node n LEFT JOIN site s ON s.id = n.site_id
      WHERE n.cli_port IS NULL AND s.cli_port IS NULL), 'telnet');
  END IF;
  RETURN NULL;
END $$ LANGUAGE plpgsql
"""

# the credentials a node would send: its own list, else its site's, else the default one
SCOPE_FN = """
CREATE FUNCTION ztnms_void_scope_consent(p_scope text, p_id integer) RETURNS void AS $$
BEGIN
  IF p_scope = 'node' THEN
    PERFORM ztnms_void_consent(ARRAY[p_id], 'telnet');
  ELSIF p_scope = 'site' THEN
    PERFORM ztnms_void_consent(ARRAY(
      SELECT n.id FROM node n WHERE n.site_id = p_id AND NOT EXISTS (
        SELECT 1 FROM cli_credential_link l WHERE l.scope = 'node' AND l.scope_id = n.id)),
      'telnet');
  ELSE
    PERFORM ztnms_void_consent(ARRAY(
      SELECT n.id FROM node n WHERE NOT EXISTS (
        SELECT 1 FROM cli_credential_link l
        WHERE (l.scope = 'node' AND l.scope_id = n.id)
           OR (l.scope = 'site' AND l.scope_id = n.site_id))), 'telnet');
  END IF;
END $$ LANGUAGE plpgsql
"""

LINK_FN = """
CREATE FUNCTION ztnms_void_link_consent() RETURNS trigger AS $$
BEGIN
  IF TG_OP <> 'INSERT' THEN PERFORM ztnms_void_scope_consent(OLD.scope, OLD.scope_id); END IF;
  IF TG_OP <> 'DELETE' THEN PERFORM ztnms_void_scope_consent(NEW.scope, NEW.scope_id); END IF;
  RETURN NULL;
END $$ LANGUAGE plpgsql
"""


def upgrade() -> None:
    op.execute("DELETE FROM node_cli_consent")
    op.add_column(
        "node_cli_consent", sa.Column("rev", sa.Integer(), nullable=False, server_default="0")
    )
    for column in ("binding", "username", "at"):
        op.alter_column("node_cli_consent", column, nullable=True)
    for statement in (VOID, NODE_FN, SERVER_FN, SITE_FN, SETTING_FN, SCOPE_FN, LINK_FN):
        op.execute(statement)
    op.execute(
        "CREATE TRIGGER site_consent_void AFTER UPDATE ON site "
        "FOR EACH ROW EXECUTE FUNCTION ztnms_void_site_consent()"
    )
    op.execute(
        "CREATE TRIGGER setting_consent_void AFTER INSERT OR UPDATE OR DELETE ON app_setting "
        "FOR EACH ROW EXECUTE FUNCTION ztnms_void_default_consent()"
    )
    op.execute(
        "CREATE TRIGGER link_consent_void AFTER INSERT OR UPDATE OR DELETE ON cli_credential_link "
        "FOR EACH ROW EXECUTE FUNCTION ztnms_void_link_consent()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER link_consent_void ON cli_credential_link")
    op.execute("DROP TRIGGER setting_consent_void ON app_setting")
    op.execute("DROP TRIGGER site_consent_void ON site")
    # 0047's triggers delete rows instead of keeping a revision
    op.execute("DELETE FROM node_cli_consent")
    op.execute(
        NODE_FN.replace(" OR NEW.site_id IS DISTINCT FROM OLD.site_id", "")
        .replace(
            "PERFORM ztnms_void_consent(ARRAY[NEW.id], 'telnet');",
            "DELETE FROM node_cli_consent WHERE node_id = NEW.id AND kind = 'telnet';",
        )
        .replace(
            "PERFORM ztnms_void_consent(ARRAY[NEW.id], 'safe');",
            "DELETE FROM node_cli_consent WHERE node_id = NEW.id AND kind = 'safe';",
        )
    )
    op.execute(
        SERVER_FN.replace(
            "PERFORM ztnms_void_consent(\n"
            "      ARRAY(SELECT id FROM node WHERE console_server_id = NEW.id), 'safe');",
            "DELETE FROM node_cli_consent WHERE kind = 'safe'\n"
            "      AND node_id IN (SELECT id FROM node WHERE console_server_id = NEW.id);",
        )
    )
    for function in (
        "ztnms_void_link_consent()",
        "ztnms_void_scope_consent(text, integer)",
        "ztnms_void_default_consent()",
        "ztnms_void_site_consent()",
        "ztnms_void_consent(integer[], text)",
    ):
        op.execute(f"DROP FUNCTION {function}")
    for column in ("binding", "username", "at"):
        op.alter_column("node_cli_consent", column, nullable=False)
    op.drop_column("node_cli_consent", "rev")
