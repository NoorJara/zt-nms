"""SAFE console servers and which serial line of one a node hangs from (ADR-094).

Pure inventory: names, addresses and the node → (server, TCP port) link. Nothing here opens a
connection; ``modules.cli.console`` does, and verifies who answers on the line.
"""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import bulk_lock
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
    await lock_lines(db)
    if server is not None:
        await bulk_lock.serialize(db)  # its address reaches every node that hangs from it
    if server is not None and server.id is not None and host.lower() != server.host.lower():
        for node in await lines_of(db, server.id):
            assert node.console_port is not None  # noqa: S101
            others = await holders(db, host, node.console_port, except_server=server.id)
            if others:
                raise ConsoleError(_taken(node.console_port, host, others))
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
    await lock_lines(db)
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
    hidden = any(unicodedata.category(ch)[0] == "C" for ch in value)
    if value and (hidden or not _EXPECTED.fullmatch(value)):
        raise ConsoleError(
            "El nombre esperado es el que muestra el prompt: de 3 a 128 caracteres, "
            "sin espacios, caracteres invisibles ni «<», «>» o «#»."
        )
    return value or None


async def set_expected_name(db: AsyncSession, node: Node, name: object | None) -> None:
    """The exact name the console prompt of ``node`` must show; empty = its discovered sysName."""
    node.console_expected_name = parse_expected_name(name)
    await db.flush()


async def find_servers(db: AsyncSession, wanted: str) -> list[ConsoleServer]:
    """The console server(s) a person means: by its name, or else by its address."""
    return match_servers(list((await db.execute(select(ConsoleServer))).scalars()), wanted)


def match_servers[S: (ConsoleServer | ServerPlan)](servers: Sequence[S], wanted: str) -> list[S]:
    text = wanted.strip().lower()
    named = [s for s in servers if s.name.lower() == text]
    if named or not text:
        return named
    try:
        host = normalize_host(wanted)
    except ConsoleError:
        return []
    return [s for s in servers if s.host.lower() == host]


async def lock_lines(db: AsyncSession) -> None:
    """One writer of console lines and servers at a time, until the transaction ends. Take it
    BEFORE locking node rows, so two writers never wait for each other."""
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("zt-console-assign"))))


MAX_ID = 2**31 - 1


def parse_id(value: object | None) -> int | None:
    """A record id from a form: empty = none; anything else must be a plain positive integer."""
    text = str(value or "").strip()
    if not text:
        return None
    if not (text.isascii() and text.isdigit() and 0 < int(text) <= MAX_ID):
        raise ConsoleError("Dato inválido en el formulario: vuelva a elegirlo de la lista.")
    return int(text)


async def holders(
    db: AsyncSession,
    host: str,
    port: int,
    *,
    except_node: int | None = None,
    except_server: int | None = None,
) -> list[tuple[Node, ConsoleServer]]:
    """The nodes that have the line ``port`` of the address ``host``, under ANY server record:
    two records with one address are one physical destination."""
    query = (
        select(Node, ConsoleServer)
        .join(ConsoleServer, ConsoleServer.id == Node.console_server_id)
        .where(func.lower(ConsoleServer.host) == host.lower(), Node.console_port == port)
        .order_by(Node.id)
    )
    if except_node is not None:
        query = query.where(Node.id != except_node)
    if except_server is not None:
        query = query.where(ConsoleServer.id != except_server)
    return [(n, s) for n, s in (await db.execute(query)).all()]


async def conflicts(db: AsyncSession) -> list[list[tuple[Node, ConsoleServer]]]:
    """Lines (address, port) that more than one node has: data to be resolved by a person."""
    rows = await db.execute(
        select(Node, ConsoleServer)
        .join(ConsoleServer, ConsoleServer.id == Node.console_server_id)
        .where(Node.console_port.is_not(None))
        .order_by(ConsoleServer.host, Node.console_port, Node.id)
    )
    lines: dict[tuple[str, int], list[tuple[Node, ConsoleServer]]] = {}
    for node, server in rows.all():
        lines.setdefault((server.host.lower(), int(node.console_port or 0)), []).append(
            (node, server)
        )
    return [held for held in lines.values() if len(held) > 1]


def _taken(port: int, host: str, others: list[tuple[Node, ConsoleServer]]) -> str:
    who = ", ".join(f"{n.shown_name or n.mgmt_ip} (servidor «{s.name}»)" for n, s in others)
    return f"La línea {port} de {host} ya está asignada a {who}."


@dataclass(frozen=True, slots=True)
class ServerPlan:
    """The server a typed name or address means: a registered one, or one to register."""

    server_id: int | None
    name: str
    host: str
    method: str
    credential_id: int | None = None

    @property
    def create(self) -> bool:
        return self.server_id is None


def plan_server(
    servers: Sequence[ConsoleServer | ServerPlan],
    wanted: str,
    *,
    protocol: str = "",
    server_credential_id: int | None = None,
    may_register: bool = False,
    name: str = "",
) -> ServerPlan:
    """Reuse the registered server ``wanted`` means (name, or else address; ``protocol`` narrows
    it), or plan its registration: administrators only, Telnet unless told otherwise."""
    wanted = wanted.strip()
    protocol = protocol.strip().lower()
    if not wanted:
        raise ConsoleError("Indique el servidor de consolas (nombre o IP).")
    if protocol and protocol not in METHODS:
        raise ConsoleError(f"Protocolo de consola desconocido: {protocol!r} (telnet o ssh).")
    found = match_servers(servers, wanted)
    if found:
        fitting = [s for s in found if not protocol or s.method == protocol]
        if not fitting:
            raise ConsoleError(
                f"«{wanted}» ya está registrado como {found[0].method}, no como {protocol}."
            )
        if len(fitting) > 1:
            names = ", ".join(sorted(s.name for s in fitting))
            raise ConsoleError(
                f"«{wanted}» coincide con varios servidores ({names}): use el nombre."
            )
        s = fitting[0]
        sid = s.server_id if isinstance(s, ServerPlan) else s.id
        return ServerPlan(sid, s.name, s.host, s.method, s.credential_id)
    if not may_register:
        raise ConsoleError(
            f"No hay un servidor de consolas «{wanted}»; registrar uno nuevo requiere un "
            "administrador."
        )
    host = normalize_host(wanted)
    label = name.strip() or wanted
    if not _NAME_RE.match(label):
        raise ConsoleError("Nombre del servidor de consolas inválido (1 a 80 caracteres).")
    if any(s.name.lower() == label.lower() for s in servers):
        raise ConsoleError(f"Ya existe un servidor de consolas llamado {label!r}.")
    method = protocol or "telnet"
    if method == "ssh" and server_credential_id is None:
        raise ConsoleError("Un servidor por SSH necesita la credencial con la que se autentica.")
    return ServerPlan(None, label, host, method, server_credential_id if method == "ssh" else None)


async def all_servers(db: AsyncSession) -> list[ConsoleServer]:
    return list((await db.execute(select(ConsoleServer).order_by(ConsoleServer.id))).scalars())


async def register(db: AsyncSession, plan: ServerPlan) -> ConsoleServer:
    return await save_server(
        db,
        server=None,
        name=plan.name,
        host=plan.host,
        method=plan.method,
        credential_id=plan.credential_id,
    )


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
    number = parse_port(port)
    # one writer of lines at a time: two saves cannot give the same line to two nodes
    await lock_lines(db)
    server = await db.get(ConsoleServer, server_id, populate_existing=True)
    if server is None:
        raise ConsoleError("El servidor de consolas elegido ya no existe.")
    if credential_id is not None and await db.get(CliCredential, credential_id) is None:
        raise ConsoleError("La credencial SAFE elegida ya no existe.")
    others = await holders(db, server.host, number, except_node=node.id)
    if others:
        raise ConsoleError(_taken(number, server.host, others))
    node.console_server_id, node.console_port = server_id, number
    node.console_credential_id = credential_id
    await db.flush()
