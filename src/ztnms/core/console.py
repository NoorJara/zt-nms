"""SAFE console servers and which serial line of one a node hangs from (ADR-094).

Pure inventory: names, addresses and the node → (server, TCP port) link. Nothing here opens a
connection; ``modules.cli.console`` does, and verifies who answers on the line.
"""

from __future__ import annotations

import ipaddress
import re

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import CliCredential, ConsoleServer, Node

METHODS = ("ssh", "telnet")
_NAME_RE = re.compile(r"^[\w .:/()-]{1,80}$")
_HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$")


class ConsoleError(ValueError):
    """A console form problem; the message (Spanish) is shown to the operator."""


def normalize_host(raw: str) -> str:
    host = (raw or "").strip()
    if not host:
        raise ConsoleError("La dirección del servidor de consolas es obligatoria.")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    if not _HOST_RE.match(host):
        raise ConsoleError("La dirección debe ser una IP o un nombre de host válido.")
    return host.lower()


def parse_port(raw: object) -> int:
    try:
        port = int(str(raw).strip())
    except ValueError:
        raise ConsoleError("El puerto de la línea debe ser un número.") from None
    if not 1 <= port <= 65535:
        raise ConsoleError("El puerto de la línea debe estar entre 1 y 65535.")
    return port


async def save_server(
    db: AsyncSession,
    *,
    server: ConsoleServer | None,
    name: str,
    host: str,
    method: str,
    credential_id: int | None,
    note: str = "",
) -> ConsoleServer:
    name = name.strip()
    if not _NAME_RE.match(name):
        raise ConsoleError(
            "El nombre es obligatorio (1 a 80 caracteres: letras, números, . : / ( ) -)."
        )
    if method not in METHODS:
        raise ConsoleError("El método debe ser ssh o telnet.")
    host = normalize_host(host)
    if credential_id is not None and await db.get(CliCredential, credential_id) is None:
        raise ConsoleError("La credencial elegida ya no existe.")
    if method == "ssh" and credential_id is None:
        raise ConsoleError("Un servidor por SSH necesita la credencial con la que se autentica.")
    if method == "telnet":
        credential_id = None  # a raw reverse-Telnet line has no login at the server
    dup = (
        await db.execute(
            select(ConsoleServer.id).where(func.lower(ConsoleServer.name) == name.lower())
        )
    ).scalar_one_or_none()
    if dup is not None and (server is None or dup != server.id):
        raise ConsoleError(f"Ya existe un servidor de consolas llamado {name!r}.")
    obj = server or ConsoleServer()
    obj.name, obj.host, obj.method = name, host, method
    obj.credential_id, obj.note = credential_id, note.strip()[:200] or None
    if server is None:
        db.add(obj)
    await db.flush()
    return obj


async def lines_of(db: AsyncSession, server_id: int) -> list[Node]:
    rows = await db.execute(
        select(Node).where(Node.console_server_id == server_id).order_by(Node.console_port)
    )
    return list(rows.scalars())


async def delete_server(db: AsyncSession, server: ConsoleServer) -> None:
    used = await lines_of(db, server.id)
    if used:
        raise ConsoleError(
            f"{len(used)} nodo(s) cuelgan de este servidor: quite primero su línea de consola."
        )
    await db.delete(server)
    await db.flush()


_EXPECTED = re.compile(r"[^\s<>#]{3,128}")


def parse_expected_name(name: object | None) -> str | None:
    value = str(name or "").strip()
    if value and not _EXPECTED.fullmatch(value):
        raise ConsoleError(
            "El nombre esperado es el que muestra el prompt: de 3 a 128 caracteres, "
            "sin espacios ni «<», «>» o «#»."
        )
    return value or None


async def set_expected_name(db: AsyncSession, node: Node, name: object | None) -> None:
    """The exact name the console prompt of ``node`` must show; empty = its discovered sysName."""
    node.console_expected_name = parse_expected_name(name)
    await db.flush()


async def find_servers(db: AsyncSession, wanted: str) -> list[ConsoleServer]:
    """The console server(s) a person means: by its name, or else by its address."""
    return match_servers(list((await db.execute(select(ConsoleServer))).scalars()), wanted)


def match_servers(servers: list[ConsoleServer], wanted: str) -> list[ConsoleServer]:
    text = wanted.strip().lower()
    named = [s for s in servers if s.name.lower() == text]
    if named or not text:
        return named
    try:
        host = normalize_host(wanted)
    except ConsoleError:
        return []
    return [s for s in servers if s.host.lower() == host]


async def assign(
    db: AsyncSession,
    node: Node,
    server_id: int | None,
    port: object | None,
    credential_id: int | None = None,
) -> None:
    """Link ``node`` to a line, or clear the link (both empty). A line serves ONE node.
    ``credential_id`` is the one credential of this node's SAFE access (none = not readable)."""
    if server_id is None and (port is None or str(port).strip() == ""):
        node.console_server_id, node.console_port = None, None
        node.console_credential_id = None
        await db.flush()
        return
    if server_id is None:
        raise ConsoleError("Elija el servidor de consolas de la línea.")
    if port is None or str(port).strip() == "":
        raise ConsoleError("Indique el puerto TCP de la línea.")
    if await db.get(ConsoleServer, server_id) is None:
        raise ConsoleError("El servidor de consolas elegido ya no existe.")
    number = parse_port(port)
    # one writer of lines at a time: two saves cannot give the same line to two nodes
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("zt-console-assign"))))
    if credential_id is not None and await db.get(CliCredential, credential_id) is None:
        raise ConsoleError("La credencial SAFE elegida ya no existe.")
    other = (
        (
            await db.execute(
                select(Node).where(
                    Node.console_server_id == server_id,
                    Node.console_port == number,
                    Node.id != node.id,
                )
            )
        )
        .scalars()
        .first()
    )
    if other is not None:
        raise ConsoleError(
            f"La línea {number} de ese servidor ya está asignada a "
            f"{other.shown_name or other.mgmt_ip}."
        )
    node.console_server_id, node.console_port = server_id, number
    node.console_credential_id = credential_id
    await db.flush()
