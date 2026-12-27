"""The SSH host keys of the management session and of the SAFE console line are kept apart.

A key was identified by (node, port, fingerprint): a node whose console line used the same TCP port
number as its management SSH shared the registry of both destinations (audit A3-02). ``scope`` is
``mgmt`` (the device itself) or ``console`` (the console server seen on the node's line).

Existing rows: the screens already showed as a console key the one whose port is the node's console
line, so those become ``console``; the rest stay ``mgmt``. If a management session used that same
port, it is left without a verified key and asks for one again (the safe direction).

Revision ID: 0053
Revises: 0052
"""

import sqlalchemy as sa
from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ssh_host_key",
        sa.Column("scope", sa.String(8), nullable=False, server_default="mgmt"),
    )
    op.execute(
        "UPDATE ssh_host_key k SET scope = 'console' FROM node n "
        "WHERE n.id = k.node_id AND n.console_server_id IS NOT NULL AND n.console_port = k.port"
    )
    op.drop_constraint("uq_ssh_host_key", "ssh_host_key", type_="unique")
    op.create_unique_constraint(
        "uq_ssh_host_key", "ssh_host_key", ["node_id", "scope", "port", "fingerprint"]
    )
    op.create_check_constraint(
        "ck_ssh_host_key_scope", "ssh_host_key", "scope IN ('mgmt', 'console')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_ssh_host_key_scope", "ssh_host_key", type_="check")
    op.drop_constraint("uq_ssh_host_key", "ssh_host_key", type_="unique")
    # the same fingerprint in both scopes would collide: keep the management one
    op.execute(
        "DELETE FROM ssh_host_key a USING ssh_host_key b WHERE a.node_id = b.node_id "
        "AND a.port = b.port AND a.fingerprint = b.fingerprint AND a.scope = 'console' "
        "AND b.scope = 'mgmt'"
    )
    # 0052 knows one registry per (node, port): a console key trusted on the port the device's own
    # SSH uses would be accepted for the device too. Those keys go back to «pending» (to be
    # verified again), never silently trusted for the other destination. The management port is
    # the node's, else the site's, else 22.
    op.execute(
        "UPDATE ssh_host_key c SET state = 'pending' FROM node n "
        "LEFT JOIN site s ON s.id = n.site_id "
        "WHERE n.id = c.node_id AND c.scope = 'console' AND c.state = 'trusted' "
        "AND (c.port = COALESCE(n.cli_port, s.cli_port, 22) OR EXISTS ("
        "SELECT 1 FROM ssh_host_key m WHERE m.node_id = c.node_id AND m.port = c.port "
        "AND m.scope = 'mgmt' AND m.state = 'trusted' AND m.fingerprint <> c.fingerprint))"
    )
    op.create_unique_constraint(
        "uq_ssh_host_key", "ssh_host_key", ["node_id", "port", "fingerprint"]
    )
    op.drop_column("ssh_host_key", "scope")
