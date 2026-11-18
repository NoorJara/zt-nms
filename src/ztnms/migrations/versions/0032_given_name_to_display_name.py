"""The name an import gave a node moves to ``display_name`` (the operator's name).

Older imports kept the file's name in ``node.sys_name`` (which discovery overwrites with the
device's own sysName) and in ``attrs.given_name``. The operator's name lives in ``display_name``,
which discovery never touches: where a node has no ``display_name`` and an imported name, that name
is moved there and the legacy key is dropped. Nothing changes where the operator already named the
node. Idempotent; the downgrade does not undo the move (``display_name`` is the right home).

Revision ID: 0032
Revises: 0031
Create Date: 2026-11-19
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE node SET display_name = left(btrim(attrs ->> 'given_name'), 255) "
        "WHERE (display_name IS NULL OR btrim(display_name) = '') "
        "AND btrim(coalesce(attrs ->> 'given_name', '')) <> ''"
    )
    op.execute("UPDATE node SET attrs = attrs - 'given_name' WHERE attrs ? 'given_name'")


def downgrade() -> None:
    """The data move is not undone: ``display_name`` is the correct home of the name."""
