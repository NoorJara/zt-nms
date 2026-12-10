"""Authorizations to send a node's password where the receiver cannot be verified (ADR-111)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import ConsoleServer, Node, NodeCliConsent, Site
from ztnms.modules.cli import access

TELNET, SAFE = "telnet", "safe"


def telnet_binding(host: str, port: int) -> dict[str, Any]:
    return {"host": host, "port": port}


def safe_binding(node: Node, server: ConsoleServer) -> dict[str, Any]:
    return {
        "server_id": server.id,
        "host": server.host,
        "method": server.method,
        "line": node.console_port,
        "credential_id": node.console_credential_id,
    }


def token(binding: dict[str, Any]) -> str:
    """What the admin saw, to be sure the same thing is authorized."""
    return hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()[:16]


async def granted(
    db: AsyncSession, node_id: int, kind: str, binding: dict[str, Any]
) -> NodeCliConsent | None:
    row = await db.get(NodeCliConsent, (node_id, kind), populate_existing=True)
    return row if row is not None and row.binding == binding else None


async def grant(
    db: AsyncSession,
    node_id: int,
    kind: str,
    binding: dict[str, Any],
    user_id: int | None,
    username: str,
) -> None:
    stmt = insert(NodeCliConsent).values(
        node_id=node_id, kind=kind, binding=binding, user_id=user_id, username=username[:64]
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["node_id", "kind"],
            set_={
                "binding": stmt.excluded.binding,
                "user_id": stmt.excluded.user_id,
                "username": stmt.excluded.username,
                "at": func.now(),
            },
        )
    )


async def revoke(db: AsyncSession, node_id: int, kind: str) -> bool:
    result = await db.execute(
        delete(NodeCliConsent).where(NodeCliConsent.node_id == node_id, NodeCliConsent.kind == kind)
    )
    return bool(getattr(result, "rowcount", 0))


async def telnet_grants(db: AsyncSession, node_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
    rows = await db.execute(
        select(NodeCliConsent.node_id, NodeCliConsent.binding).where(
            NodeCliConsent.node_id.in_(node_ids), NodeCliConsent.kind == TELNET
        )
    )
    return {row.node_id: row.binding for row in rows}


async def _telnet_port(db: AsyncSession, site: Site | None, node: Node) -> int | None:
    """The Telnet port the node would be reached on; None when it does not use Telnet."""
    try:
        method, port, _, _ = await access.access_endpoint(db, site, node.cli_method, node.cli_port)
    except access.CliNotConfiguredError:
        return None
    return port if method == TELNET else None


def _line_server(node: Node, servers: dict[int, ConsoleServer]) -> ConsoleServer | None:
    """The console server of a COMPLETE SAFE line (server, port and credential)."""
    if not (node.console_server_id and node.console_port and node.console_credential_id):
        return None
    return servers.get(node.console_server_id)


async def current_binding(db: AsyncSession, node: Node, kind: str) -> dict[str, Any] | None:
    """What would be authorized now; None when the node does not use that route."""
    if kind == TELNET:
        port = await _telnet_port(db, await db.get(Site, node.site_id), node)
        return None if port is None else telnet_binding(str(node.mgmt_ip), port)
    if node.console_server_id is None:
        return None
    server = await db.get(ConsoleServer, node.console_server_id)
    found = None if server is None else _line_server(node, {server.id: server})
    return None if found is None else safe_binding(node, found)


def _detail(kind: str, binding: dict[str, Any]) -> str:
    if kind == TELNET:
        return f"{binding['host']}, puerto {binding['port']}"
    return f"la línea {binding['line']} de {binding['host']} ({binding['method']})"


@dataclass(frozen=True, slots=True)
class Item:
    node: Node
    kind: str
    token: str
    detail: str
    granted: NodeCliConsent | None = None


async def of_node(db: AsyncSession, node: Node) -> dict[str, Item | None]:
    out: dict[str, Item | None] = {}
    for kind in (TELNET, SAFE):
        binding = await current_binding(db, node, kind)
        out[kind] = (
            None
            if binding is None
            else Item(
                node,
                kind,
                token(binding),
                _detail(kind, binding),
                await granted(db, node.id, kind, binding),
            )
        )
    return out


async def pending(db: AsyncSession, limit: int = 500) -> list[Item]:
    """Nodes that use Telnet or have a complete SAFE line and are not authorized. Loaded in bulk:
    the access method is resolved once per distinct (site, method, port)."""
    nodes = (
        await db.execute(select(Node).where(Node.origin != "internal").order_by(Node.mgmt_ip))
    ).scalars()
    sites = {s.id: s for s in (await db.execute(select(Site))).scalars()}
    servers = {s.id: s for s in (await db.execute(select(ConsoleServer))).scalars()}
    granted_rows = (await db.execute(select(NodeCliConsent))).scalars()
    done = {(row.node_id, row.kind): row.binding for row in granted_rows}
    ports: dict[tuple[int, str | None, int | None], int | None] = {}
    out: list[Item] = []
    for node in nodes.all():
        where = (node.site_id, node.cli_method, node.cli_port)
        if where not in ports:
            ports[where] = await _telnet_port(db, sites.get(node.site_id), node)
        found: list[tuple[str, dict[str, Any]]] = []
        if (port := ports[where]) is not None:
            found.append((TELNET, telnet_binding(str(node.mgmt_ip), port)))
        if (server := _line_server(node, servers)) is not None:
            found.append((SAFE, safe_binding(node, server)))
        out += [
            Item(node, kind, token(binding), _detail(kind, binding))
            for kind, binding in found
            if done.get((node.id, kind)) != binding
        ]
        if len(out) >= limit:
            break
    return out[:limit]
