"""Whether a node's CLI can be opened without configuring anything.

Nothing is probed: the state comes from the effective configuration (the same one discovery uses),
the SSH identity of the management port and what the last real connection attempt found. "Listo"
needs an attempt that worked with exactly what is configured now."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import structlog
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core.models import (
    CliCredential,
    CliCredentialLink,
    Node,
    NodeCliReach,
    Site,
    SshHostKey,
)
from ztnms.modules.cli import access, consent

log = structlog.get_logger()

OK, UNREACHABLE, AUTH, HOSTKEY = "ok", "unreachable", "auth", "hostkey"
NOTE_TIMEOUT_S = 3  # the note is never worth delaying a run (and its audit) longer than this


@dataclass(frozen=True, slots=True)
class State:
    code: str  # ready | untried | trust | changed | setup | consent | none | nocmd
    label: str
    why: str


READY = State("ready", "Listo", "El último intento abrió la sesión.")
UNTRIED = State("untried", "Sin probar", "Configurado; todavía no se ha abierto una sesión.")


def stamp(
    host: str, method: str, port: int, credentials: Iterable[tuple[int, str]],
    fingerprints: Iterable[str],
) -> dict[str, Any]:  # fmt: skip
    """What an outcome was obtained with. ``credentials``: (id, digest) in order of use."""
    return {
        "host": host,
        "method": method,
        "port": port,
        "credentials": [[i, d] for i, d in credentials],
        "keys": sorted(fingerprints) if method == "ssh" else [],
    }


async def remember(
    factory: async_sessionmaker[AsyncSession], node_id: int, outcome: str,
    used: dict[str, Any], at: datetime,
) -> None:  # fmt: skip
    """Keep the outcome of the attempt started at ``at``; an older attempt that ends later does not
    replace a newer one. Own short transaction, best effort."""
    stmt = insert(NodeCliReach).values(node_id=node_id, state=outcome, stamp=used, at=at)
    stmt = stmt.on_conflict_do_update(
        index_elements=["node_id"],
        set_={"state": stmt.excluded.state, "stamp": stmt.excluded.stamp, "at": stmt.excluded.at},
        where=NodeCliReach.at <= stmt.excluded.at,
    )
    try:
        async with asyncio.timeout(NOTE_TIMEOUT_S), factory() as db:
            await db.execute(text("SET LOCAL lock_timeout = '2s'"))
            await db.execute(stmt)
            await db.commit()
    except Exception as exc:
        log.warning("cli_reach_not_saved", node_id=node_id, error=type(exc).__name__)


def _has_console(profile_id: str | None) -> bool:
    from ztnms.modules.discovery.service import catalog

    profile = catalog().get(profile_id or "")
    spec = profile.cli if profile else None
    return spec is not None and any("console" in i.resolved_uses for i in spec.allowed.values())


async def key_states(db: AsyncSession, node_ids: Sequence[int]) -> dict[tuple[int, int], set[str]]:
    """(node, port) -> states of its host keys: an SSH connection is judged port by port."""
    rows = await db.execute(
        select(SshHostKey.node_id, SshHostKey.port, SshHostKey.state).where(
            SshHostKey.node_id.in_(node_ids),
            SshHostKey.scope == "mgmt",
            SshHostKey.state.in_(("trusted", "pending")),
        )
    )
    out: dict[tuple[int, int], set[str]] = {}
    for node_id, port, state in rows.all():
        out.setdefault((node_id, port), set()).add(state)
    return out


def port_state(kinds: set[str]) -> str:
    """``verified`` | ``changed`` | ``pending`` | ``unregistered``, for one port."""
    if "trusted" in kinds:
        return "changed" if "pending" in kinds else "verified"
    return "pending" if "pending" in kinds else "unregistered"


async def states(db: AsyncSession, nodes: Sequence[Node]) -> dict[int, State]:
    if not nodes:
        return {}
    ids_wanted = [n.id for n in nodes]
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
    digests = {
        c.id: access.credential_digest(c.username, c.secret_enc)
        for c in (await db.execute(select(CliCredential))).scalars()
    }
    keys = await key_states(db, ids_wanted)
    trusted: dict[tuple[int, int], list[str]] = {}
    for node_id, port_, fingerprint in (
        await db.execute(
            select(SshHostKey.node_id, SshHostKey.port, SshHostKey.fingerprint).where(
                SshHostKey.node_id.in_(ids_wanted),
                SshHostKey.scope == "mgmt",
                SshHostKey.state == "trusted",
            )
        )
    ).all():
        trusted.setdefault((node_id, port_), []).append(fingerprint)
    notes = {
        r.node_id: r
        for r in (
            await db.execute(
                select(NodeCliReach)
                .where(NodeCliReach.node_id.in_(ids_wanted))
                .execution_options(populate_existing=True)
            )
        ).scalars()
    }
    authorized = await consent.telnet_grants(db, ids_wanted)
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
        if not _has_console(node.profile_id):
            why = "El perfil del equipo no define comandos de consola."
            out[node.id] = State("nocmd", "Sin comandos", why)
            continue
        method, port = endpoint or (None, None)
        if method is None or port is None:
            out[node.id] = State("setup", "Configurar", "Falta el método (SSH o Telnet).")
            continue
        if not ids:
            out[node.id] = State("setup", "Configurar", "Falta una credencial SSH/Telnet.")
            continue
        if method == "telnet" and authorized.get(node.id) != consent.telnet_binding(
            str(node.mgmt_ip), port, ids
        ):
            why = "Telnet envía la contraseña en texto plano: falta autorizarlo."
            out[node.id] = State("consent", "Autorizar Telnet", why)
            continue
        note = notes.get(node.id)
        now = stamp(
            str(node.mgmt_ip), method, port, [(i, digests.get(i, "")) for i in ids],
            trusted.get((node.id, port), []),
        )  # fmt: skip
        last = note.state if note is not None and note.stamp == now else None
        key = port_state(keys.get((node.id, port), set())) if method == "ssh" else None
        if key == "changed" or last == HOSTKEY:
            out[node.id] = State("changed", "Revisar clave", "La clave SSH cambió.")
        elif last == UNREACHABLE:
            out[node.id] = State(
                "none", "Sin acceso", f"El último intento por {method} no pudo conectar."
            )
        elif last == AUTH:
            out[node.id] = State("setup", "Configurar", "El equipo rechazó la credencial.")
        elif key in ("pending", "unregistered"):
            out[node.id] = State("trust", "Aceptar clave", "Falta aceptar la clave SSH.")
        else:
            out[node.id] = READY if last == OK else UNTRIED
    return out
