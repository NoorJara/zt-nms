"""Authorizations to send a node's password where the receiver cannot be verified (ADR-111)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import cli_credentials as pool
from ztnms.core.models import (
    CliCredential,
    CliCredentialLink,
    ConsoleServer,
    Node,
    NodeCliConsent,
    Site,
)
from ztnms.modules.cli import access

TELNET, SAFE = "telnet", "safe"


def telnet_binding(host: str, port: int, credential_ids: Sequence[int | None]) -> dict[str, Any]:
    """Where the password goes and WHICH credential sets may be sent there, in order."""
    return {"host": host, "port": port, "credentials": [i for i in credential_ids if i]}


def safe_binding(node: Node, server: ConsoleServer) -> dict[str, Any]:
    return {
        "server_id": server.id,
        "host": server.host,
        "method": server.method,
        "line": node.console_port,
        "credential_id": node.console_credential_id,
    }


def token(binding: dict[str, Any], rev: int) -> str:
    """What the admin saw, to be sure the same thing is authorized: the content and the revision
    (a change that was later undone leaves the content alike, not the revision)."""
    seen = json.dumps([binding, rev], sort_keys=True)
    return hashlib.sha256(seen.encode()).hexdigest()[:16]


async def revision(db: AsyncSession, node_id: int, kind: str) -> int:
    """Read it BEFORE reading the configuration that is about to be authorized."""
    stmt = select(NodeCliConsent.rev).where(
        NodeCliConsent.node_id == node_id, NodeCliConsent.kind == kind
    )
    return (await db.execute(stmt)).scalar_one_or_none() or 0


async def granted(
    db: AsyncSession, node_id: int, kind: str, binding: dict[str, Any]
) -> NodeCliConsent | None:
    row = await db.get(NodeCliConsent, (node_id, kind), populate_existing=True)
    return row if row is not None and row.binding == binding else None


async def grant(
    db: AsyncSession, node_id: int, kind: str, binding: dict[str, Any],
    user_id: int | None, username: str, *, seen: int,
) -> bool:  # fmt: skip
    """Record it only if nothing it covers changed since revision ``seen``. The database decides:
    a change that commits in between makes this write nothing."""
    # The row's foreign key locks the node. Taking that first means waiting for an edit of the node
    # while holding nothing it could need: the edit voids this same authorization (deadlock).
    await db.execute(
        select(Node.id).where(Node.id == node_id).with_for_update(read=True, key_share=True)
    )
    stmt = insert(NodeCliConsent).values(
        node_id=node_id, kind=kind, rev=seen, binding=binding, user_id=user_id,
        username=username[:64], at=func.now(),
    )  # fmt: skip
    stmt = stmt.on_conflict_do_update(
        index_elements=["node_id", "kind"],
        set_={
            "binding": stmt.excluded.binding,
            "user_id": stmt.excluded.user_id,
            "username": stmt.excluded.username,
            "at": func.now(),
        },
        where=NodeCliConsent.rev == seen,
    )
    return (await db.execute(stmt.returning(NodeCliConsent.node_id))).first() is not None


async def revoke(db: AsyncSession, node_id: int, kind: str) -> bool:
    result = await db.execute(
        update(NodeCliConsent)
        .where(
            NodeCliConsent.node_id == node_id,
            NodeCliConsent.kind == kind,
            NodeCliConsent.binding.is_not(None),
        )
        .values(rev=NodeCliConsent.rev + 1, binding=None, user_id=None, username=None, at=None)
    )
    return bool(getattr(result, "rowcount", 0))


async def telnet_grants(db: AsyncSession, node_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
    rows = await db.execute(
        select(NodeCliConsent.node_id, NodeCliConsent.binding).where(
            NodeCliConsent.node_id.in_(node_ids), NodeCliConsent.kind == TELNET
        )
    )
    return {row.node_id: row.binding for row in rows if row.binding is not None}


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
        if port is None:
            return None
        creds, _ = await pool.effective_chain(db, node.id, node.site_id)
        if not creds:
            return None
        return telnet_binding(str(node.mgmt_ip), port, [c.id for c in creds])
    if node.console_server_id is None:
        return None
    server = await db.get(ConsoleServer, node.console_server_id, populate_existing=True)
    found = None if server is None else _line_server(node, {server.id: server})
    return None if found is None else safe_binding(node, found)


def _detail(kind: str, binding: dict[str, Any], names: dict[int, str]) -> str:
    if kind == TELNET:
        sets = ", ".join(f"«{names.get(i, '?')}»" for i in binding["credentials"])
        return f"{binding['host']}, puerto {binding['port']}, con {sets}"
    name = names.get(binding["credential_id"], "?")
    return f"la línea {binding['line']} de {binding['host']} ({binding['method']}), con «{name}»"


async def _credential_names(db: AsyncSession) -> dict[int, str]:
    rows = await db.execute(select(CliCredential.id, CliCredential.name))
    return {row.id: row.name for row in rows}


@dataclass(frozen=True, slots=True)
class Item:
    node: Node
    kind: str
    token: str
    detail: str
    granted: NodeCliConsent | None = None


async def of_node(db: AsyncSession, node: Node) -> dict[str, Item | None]:
    names = await _credential_names(db)
    out: dict[str, Item | None] = {}
    for kind in (TELNET, SAFE):
        seen = await revision(db, node.id, kind)
        binding = await current_binding(db, node, kind)
        out[kind] = (
            None
            if binding is None
            else Item(
                node,
                kind,
                token(binding, seen),
                _detail(kind, binding, names),
                await granted(db, node.id, kind, binding),
            )
        )
    return out


async def pending(db: AsyncSession, node_ids: Sequence[int] | None = None) -> list[Item]:
    """Nodes (all, or ``node_ids``) that use Telnet or have a complete SAFE line and are not
    authorized. Loaded in bulk: the access method is resolved once per (site, method, port).
    The revisions are read first, for the same reason as in ``revision``."""
    rows = (
        await db.execute(select(NodeCliConsent).execution_options(populate_existing=True))
    ).scalars()
    done = {(r.node_id, r.kind): (r.rev, r.binding) for r in rows}
    stmt = select(Node).where(Node.origin != "internal").order_by(Node.mgmt_ip)
    if node_ids is not None:
        stmt = stmt.where(Node.id.in_(list(node_ids) or [0]))
    nodes = (await db.execute(stmt.execution_options(populate_existing=True))).scalars().all()
    sites = {s.id: s for s in (await db.execute(select(Site))).scalars()}
    servers = {s.id: s for s in (await db.execute(select(ConsoleServer))).scalars()}
    names = await _credential_names(db)
    chains: dict[tuple[str, int], list[int]] = {}
    links = await db.execute(
        select(CliCredentialLink).order_by(CliCredentialLink.position, CliCredentialLink.id)
    )
    for link in links.scalars():
        chains.setdefault((link.scope, link.scope_id), []).append(link.credential_id)
    ports: dict[tuple[int, str | None, int | None], int | None] = {}
    out: list[Item] = []
    for node in nodes:
        where = (node.site_id, node.cli_method, node.cli_port)
        if where not in ports:
            ports[where] = await _telnet_port(db, sites.get(node.site_id), node)
        found: list[tuple[str, dict[str, Any]]] = []
        chain = (
            chains.get(("node", node.id))
            or chains.get(("site", node.site_id))
            or chains.get(("default", 0))
        )
        if (port := ports[where]) is not None and chain:
            found.append((TELNET, telnet_binding(str(node.mgmt_ip), port, chain)))
        if (server := _line_server(node, servers)) is not None:
            found.append((SAFE, safe_binding(node, server)))
        for kind, binding in found:
            seen, current = done.get((node.id, kind), (0, None))
            if current != binding:
                detail = _detail(kind, binding, names)
                out.append(Item(node, kind, token(binding, seen), detail))
    return out
