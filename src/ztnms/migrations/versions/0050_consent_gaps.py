"""The two ways round the send gate, and the order of the locks (review of d69d07c).

A default setting renamed away, or a TRUNCATE, changed what a session would send without passing
through ``cli_send_gate`` nor voiding authorizations. And voiding now locks the nodes first, so that
it waits for an edit of a node before holding the authorization row that edit needs.

Revision ID: 0050
Revises: 0049
"""

from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None

VOID = """
CREATE OR REPLACE FUNCTION ztnms_void_consent(p_ids integer[], p_kind text) RETURNS void AS $$
BEGIN
  PERFORM 1 FROM node WHERE id = ANY(p_ids) ORDER BY id FOR KEY SHARE;
  INSERT INTO node_cli_consent (node_id, kind, rev, binding, user_id, username, at)
  SELECT n.id, p_kind, 1, NULL, NULL, NULL, NULL FROM node n WHERE n.id = ANY(p_ids) ORDER BY n.id
  ON CONFLICT (node_id, kind) DO UPDATE SET
    rev = node_cli_consent.rev + 1, binding = NULL, user_id = NULL, username = NULL, at = NULL;
END $$ LANGUAGE plpgsql
"""

# as in 0048
VOID_BEFORE = """
CREATE OR REPLACE FUNCTION ztnms_void_consent(p_ids integer[], p_kind text) RETURNS void AS $$
  INSERT INTO node_cli_consent (node_id, kind, rev, binding, user_id, username, at)
  SELECT n.id, p_kind, 1, NULL, NULL, NULL, NULL FROM node n WHERE n.id = ANY(p_ids) ORDER BY n.id
  ON CONFLICT (node_id, kind) DO UPDATE SET
    rev = node_cli_consent.rev + 1, binding = NULL, user_id = NULL, username = NULL, at = NULL
$$ LANGUAGE sql
"""

# what one default key governs: the nodes where neither the node nor its site says otherwise
BY_KEY = """
CREATE FUNCTION ztnms_void_default_key(p_key text) RETURNS void AS $$
BEGIN
  IF p_key = 'cli.default_method' THEN
    PERFORM ztnms_void_consent(ARRAY(
      SELECT n.id FROM node n LEFT JOIN site s ON s.id = n.site_id
      WHERE n.cli_method IS NULL AND s.cli_method IS NULL), 'telnet');
  ELSIF p_key = 'cli.default_port_telnet' THEN
    PERFORM ztnms_void_consent(ARRAY(
      SELECT n.id FROM node n LEFT JOIN site s ON s.id = n.site_id
      WHERE n.cli_port IS NULL AND s.cli_port IS NULL), 'telnet');
  END IF;
END $$ LANGUAGE plpgsql
"""

SETTING = """
CREATE OR REPLACE FUNCTION ztnms_void_default_consent() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'UPDATE' AND OLD.key = NEW.key THEN
    IF to_jsonb(OLD.value) IS DISTINCT FROM to_jsonb(NEW.value) THEN
      PERFORM ztnms_void_default_key(NEW.key);
    END IF;
    RETURN NULL;
  END IF;
  IF TG_OP <> 'INSERT' THEN PERFORM ztnms_void_default_key(OLD.key); END IF;
  IF TG_OP <> 'DELETE' THEN PERFORM ztnms_void_default_key(NEW.key); END IF;
  RETURN NULL;
END $$ LANGUAGE plpgsql
"""

# as in 0048
SETTING_BEFORE = """
CREATE OR REPLACE FUNCTION ztnms_void_default_consent() RETURNS trigger AS $$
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

TRUNCATED = """
CREATE FUNCTION ztnms_void_truncated() RETURNS trigger AS $$
BEGIN
  LOCK TABLE cli_send_gate IN ROW EXCLUSIVE MODE;
  PERFORM ztnms_void_consent(ARRAY(SELECT id FROM node), 'telnet');
  RETURN NULL;
END $$ LANGUAGE plpgsql
"""

RENAMED = "OLD.key LIKE 'cli.default%' OR NEW.key LIKE 'cli.default%'"


def _setting_gate(update_condition: str) -> None:
    op.execute("DROP TRIGGER setting_send_gate ON app_setting")
    op.execute(
        "CREATE TRIGGER setting_send_gate BEFORE INSERT ON app_setting FOR EACH ROW "
        "WHEN (NEW.key LIKE 'cli.default%') EXECUTE FUNCTION ztnms_enter_send_gate()"
    )
    op.execute(
        "CREATE TRIGGER setting_changed_send_gate BEFORE UPDATE ON app_setting FOR EACH ROW "
        f"WHEN ({update_condition}) EXECUTE FUNCTION ztnms_enter_send_gate()"
    )


def upgrade() -> None:
    for statement in (VOID, BY_KEY, SETTING, TRUNCATED):
        op.execute(statement)
    _setting_gate(RENAMED)
    for name, table in (
        ("setting_truncated", "app_setting"),
        ("link_truncated", "cli_credential_link"),
    ):
        op.execute(
            f"CREATE TRIGGER {name} BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION ztnms_void_truncated()"
        )


def downgrade() -> None:
    # same order as every writer (setting or list first, gate last)
    op.execute("LOCK TABLE app_setting, cli_credential_link IN ACCESS EXCLUSIVE MODE")
    op.execute("DROP TRIGGER setting_truncated ON app_setting")
    op.execute("DROP TRIGGER link_truncated ON cli_credential_link")
    op.execute("DROP TRIGGER setting_changed_send_gate ON app_setting")
    op.execute("DROP TRIGGER setting_send_gate ON app_setting")
    op.execute(
        "CREATE TRIGGER setting_send_gate BEFORE INSERT OR UPDATE ON app_setting FOR EACH ROW "
        "WHEN (NEW.key LIKE 'cli.default%') EXECUTE FUNCTION ztnms_enter_send_gate()"
    )
    op.execute(SETTING_BEFORE)
    op.execute(VOID_BEFORE)
    op.execute("DROP FUNCTION ztnms_void_truncated()")
    op.execute("DROP FUNCTION ztnms_void_default_key(text)")
