"""Whether a node's CLI can be opened without configuring anything.

Nothing is probed: the state comes from the effective configuration (the same one discovery uses),
the SSH identity of the node and what the last real connection attempt found."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import cast, func, literal, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.types import Text

from ztnms.core import ssh_hostkeys
from ztnms.core.models import CliCredentialLink, Node, Site
from ztnms.modules.cli import access

log = structlog.get_logger()

KEY = "cli_reach"  # in Node.attrs: the outcome of the last connection attempt
OK, UNREACHABLE, AUTH = "ok", "unreachable", "auth"


@dataclass(frozen=True, slots=True)
class State:
    code: str  # ready | trust | changed | setup | none
    label: str
    why: str


READY = State("ready", "Listo", "Se abre sin configurar nada.")


async def remember(
    factory: async_sessionmaker[AsyncSession], node_id: int, outcome: str, used: access.CliAccess,
    credential_ids: Sequence[int | None],
) -> None:  # fmt: skip
    """Keep the outcome with what it was obtained with, so it stops counting when that changes.
    Own short transaction, best effort: a run is never failed or kept waiting for this note."""
    value = {
        "state": outcome,
        "method": used.method,
        "port": used.port,
        "credentials": list(credential_ids),
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    try:
        async with factory() as db:
            await db.execute(text("SET LOCAL lock_timeout = '2s'"))
            await db.execute(
                update(Node)
                .where(Node.id == node_id)
                .values(
                    attrs=func.jsonb_set(
                        Node.attrs,
                        cast(literal("{" + KEY + "}"), ARRAY(Text)),
                        literal(value, JSONB),
                    )
                )
            )
            await db.commit()
    except Exception as exc:
        log.warning("cli_reach_not_saved", node_id=node_id, error=type(exc).__name__)


def _recorded(node: Node, method: str, port: int, credential_ids: list[int]) -> str | None:
    last: Any = (node.attrs or {}).get(KEY)
    if not isinstance(last, dict):
        return None
    now = (method, port, credential_ids)
    if (last.get("method"), last.get("port"), last.get("credentials")) != now:
        return None  # obtained with another configuration
    return str(last.get("state"))


async def states(db: AsyncSession, nodes: Sequence[Node]) -> dict[int, State]:
    if not nodes:
        return {}
    sites = {
        s.id: s
        for s in (
            await db.execute(select(Site).where(Site.id.in_({n.site_id for n in nodes})))
        ).scalars()
    }
    chains: dict[tuple[str, int], list[int]] = {}
    rows = await db.execute(
        select(
            CliCredentialLink.scope, CliCredentialLink.scope_id, CliCredentialLink.credential_id
        ).order_by(CliCredentialLink.position, CliCredentialLink.id)
    )
    for scope, scope_id, credential_id in rows.all():
        chains.setdefault((scope, scope_id), []).append(credential_id)
    keys = await ssh_hostkeys.states(db, [n.id for n in nodes])
    transition = await ssh_hostkeys.transition(db)
    endpoints: dict[tuple[int, str | None, int | None], tuple[str | None, int | None] | None] = {}
    out: dict[int, State] = {}
    for node in nodes:
        where = (node.site_id, node.cli_method, node.cli_port)
        if where not in endpoints:
            try:
                method, port, _, _ = await access.access_endpoint(
                    db, sites.get(node.site_id), node.cli_method, node.cli_port
                )
                endpoints[where] = (method, port)
            except access.CliNotConfiguredError:
                endpoints[where] = None
        endpoint = endpoints[where]
        ids = (
            chains.get(("node", node.id))
            or chains.get(("site", node.site_id))
            or chains.get(("default", 0))
            or []
        )
        if endpoint is not None and endpoint[0] == "none":
            out[node.id] = State("none", "Sin acceso", "El acceso CLI está deshabilitado.")
            continue
        method, port = endpoint or (None, None)
        if method is None or port is None:
            out[node.id] = State("setup", "Configurar", "Falta el método (SSH o Telnet).")
        elif not ids:
            out[node.id] = State("setup", "Configurar", "Falta una credencial SSH/Telnet.")
        else:
            last = _recorded(node, method, port, ids)
            key = keys.get(node.id) if method == "ssh" else None
            reported = bool(
                transition and transition.active() and node.id <= transition.max_node_id
            )
            if key == "changed":
                out[node.id] = State("changed", "Revisar clave", "La clave SSH cambió.")
            elif last == UNREACHABLE:
                out[node.id] = State(
                    "none", "Sin acceso", f"El último intento por {method} no pudo conectar."
                )
            elif last == AUTH:
                out[node.id] = State("setup", "Configurar", "El equipo rechazó la credencial.")
            elif key in ("pending", "unregistered") and not reported:
                out[node.id] = State("trust", "Aceptar clave", "Falta aceptar la clave SSH.")
            else:
                out[node.id] = READY
    return out
