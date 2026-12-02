"""A console line (server address, TCP port) serves one node, under any server record (ADR-101).

Enforced on CHANGES only: nodes that already share a line keep their data until a person
resolves it (the application shows the conflict and does not open that line).

Revision ID: 0043
Revises: 0042
"""

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE FUNCTION zt_console_line_node() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.console_server_id IS NULL OR NEW.console_port IS NULL THEN RETURN NEW; END IF;
  IF TG_OP = 'UPDATE' AND OLD.console_server_id IS NOT DISTINCT FROM NEW.console_server_id
     AND OLD.console_port IS NOT DISTINCT FROM NEW.console_port THEN RETURN NEW; END IF;
  PERFORM pg_advisory_xact_lock(hashtext('zt-console-assign'));
  IF EXISTS (
    SELECT 1 FROM node n
      JOIN console_server s ON s.id = n.console_server_id
      JOIN console_server mine ON mine.id = NEW.console_server_id
     WHERE lower(s.host) = lower(mine.host) AND n.console_port = NEW.console_port
       AND n.id <> NEW.id
  ) THEN
    RAISE unique_violation USING MESSAGE = 'console line already assigned to another node';
  END IF;
  RETURN NEW;
END $$""")
    op.execute("""
CREATE TRIGGER node_console_line_unique BEFORE INSERT OR UPDATE OF console_server_id, console_port
ON node FOR EACH ROW EXECUTE FUNCTION zt_console_line_node()""")
    op.execute("""
CREATE FUNCTION zt_console_line_server() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF lower(OLD.host) = lower(NEW.host) THEN RETURN NEW; END IF;
  PERFORM pg_advisory_xact_lock(hashtext('zt-console-assign'));
  IF EXISTS (
    SELECT 1 FROM node mine
      JOIN node n ON n.console_port = mine.console_port AND n.id <> mine.id
      JOIN console_server s ON s.id = n.console_server_id AND s.id <> NEW.id
     WHERE mine.console_server_id = NEW.id AND lower(s.host) = lower(NEW.host)
  ) THEN
    RAISE unique_violation USING MESSAGE = 'console line already assigned to another node';
  END IF;
  RETURN NEW;
END $$""")
    op.execute("""
CREATE TRIGGER console_server_line_unique BEFORE UPDATE OF host
ON console_server FOR EACH ROW EXECUTE FUNCTION zt_console_line_server()""")


def downgrade() -> None:
    op.execute("DROP TRIGGER console_server_line_unique ON console_server")
    op.execute("DROP FUNCTION zt_console_line_server()")
    op.execute("DROP TRIGGER node_console_line_unique ON node")
    op.execute("DROP FUNCTION zt_console_line_node()")
