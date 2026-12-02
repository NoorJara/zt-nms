"""A read-only reading through a node's SAFE console line (ADR-094).

Used when the usual management path (SNMP, SSH on the management IP) does not answer. The path:

1. the node's console server, line (TCP port) and SAFE credential come from the inventory. That one
   credential is the only one ever sent down the line (never the management chain), and only one
   session at a time runs on a line, whichever process asks (ADR-098);
2. zt-nms connects to that line: SSH (host key verified per node and line, as ADR-050) or reverse
   Telnet;
3. the line is woken with Enter and the host name of the first exec prompt is compared with the
   node's discovered sysName BEFORE
   the first command is sent: another device's prompt stops the session, nothing is read;
4. only the profile's ``live`` command key is sent (the same gate as every CLI use), the number is
   taken from its output with the profile's regex, and the session is closed.

It never configures anything and never sends a free-text line.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import text as sql
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import ssh_hostkeys
from ztnms.core.audit import Actor, record
from ztnms.core.cli_spec import CliRefusedError, CliSpec
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.models import CliCredential, ConsoleServer, Node
from ztnms.modules.cli import hostkey_alerts, service
from ztnms.modules.cli.errors import (
    CliAuthError,
    CliError,
    CliHostKeyError,
    ConsoleIdentityError,
    classify,
)
from ztnms.modules.cli.session import CliSession
from ztnms.modules.cli.transport import SshTransport, TelnetTransport, Transport

log = structlog.get_logger()
LINE_WAIT_S = 60.0  # how long a second request waits for a busy line before giving up
# after «quit»: how long the line is still held waiting for it to show that the session ended
LINE_SETTLE_S = 5.0


class LineBusyError(Exception):
    """Another session holds the line."""


class ConsoleNotConfiguredError(Exception):
    """The node has no console line, or what the reading needs is missing. Spanish message."""


@dataclass(frozen=True, slots=True)
class ConsoleRead:
    ok: bool
    metric: str
    label: str = ""
    unit: str = ""
    value: float | None = None
    at: datetime | None = None
    via: str = ""  # «consola SAFE «srv» · línea 7001 (ssh)»
    command: str = ""
    error: str = ""
    # "": ok or plain failure | identity | hostkey_unknown | hostkey_changed | hostkey_unstable
    kind: str = ""
    seen: str = ""  # the prompt that did not match (identity)


def expected_names(node: Node) -> set[str]:
    """What the device must call itself: its discovered sysName, whole. The operator's own name is
    editable and proves nothing, and neither does a shortened form (ADR-098)."""
    name = (node.sys_name or "").strip()
    return {name} if len(name) >= 3 else set()


def _prompt_line(text: str) -> str:
    lines = [ln for ln in text.replace("\r", "").split("\n") if ln.strip()]
    return lines[-1].strip() if lines else ""


# the shapes of an exec prompt, each with the host name as a whole: ``<name>`` (VRP),
# ``RP/0/RP0/CPU0:name#`` (IOS XR) and ``name#`` / ``name>``
_PROMPTS = (
    re.compile(r"<([^<>\s]+)>"),
    re.compile(r"RP/\d+/\w+/CPU\d+:([^\s:#>]+)#"),
    re.compile(r"([^\s<>#]+)[#>]"),
)


def hostname_of(prompt: str) -> str | None:
    """The host name an exec prompt shows, entire (``PE1/2`` and ``PE1:B`` are not ``PE1``)."""
    for shape in _PROMPTS:
        found = shape.fullmatch(prompt.strip())
        if found:
            return found.group(1)
    return None


_LOOKS_LIKE_PROMPT = re.compile(r"[#>$%]\s*$")


def names_match(prompt: str, names: set[str]) -> bool:
    shown = hostname_of(prompt)
    return shown is not None and shown.casefold() in {n.casefold() for n in names}


def identity_check(names: set[str]):  # type: ignore[no-untyped-def]
    """The ``on_prompt`` of the login: the host name of the prompt must BE the node's sysName;
    anything else is another device."""

    def check(text: str) -> None:
        prompt = _prompt_line(text)
        if not names:
            raise ConsoleIdentityError(
                "el nodo no tiene un sysName descubierto con qué verificar la línea", prompt[:80]
            )
        if not names_match(prompt, names):
            raise ConsoleIdentityError("la línea no responde el equipo esperado", prompt[:80])

    return check


@contextlib.asynccontextmanager
async def line_lock(db: AsyncSession, host: str, port: int, wait_s: float) -> AsyncIterator[None]:
    """One session per physical line, across processes (web and worker): a PostgreSQL advisory lock
    on (server address, port), held on its own connection and released with its transaction."""
    engine = db.bind
    assert isinstance(engine, AsyncEngine)  # noqa: S101
    key = f"zt-console-line:{host.lower()}:{port}"
    deadline = time.monotonic() + wait_s
    async with engine.connect() as conn, conn.begin():
        while not await conn.scalar(
            sql("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key}
        ):
            if time.monotonic() >= deadline:
                raise LineBusyError("la línea está ocupada por otra sesión de zt-nms")
            await asyncio.sleep(0.2)
        yield


def _secret(box: SecretBox, cred: CliCredential) -> tuple[str, str]:
    return cred.username, str(json.loads(box.decrypt(cred.secret_enc)).get("password", ""))


def via_words(server: ConsoleServer, port: int) -> str:
    return f"consola SAFE «{server.name}» · línea {port} ({server.method})"


@dataclass(frozen=True, slots=True)
class ConsoleRun:
    """What one session through a node's line produced (the diagnosis and the chat share it)."""

    ok: bool
    via: str
    outputs: dict[str, str]  # key -> text, for the keys that ran
    commands: dict[str, str]  # key -> the command line sent
    # "": ok | identity | hostkey_* | timeout | auth_rejected | unreachable | error
    kind: str = ""
    error: str = ""
    seen: str = ""  # the prompt that did not match (identity)
    verified_at: datetime | None = None  # the prompt carried the node's name (identity proven)
    verified_prompt: str = ""
    seconds: float = 0.0
    credential: str = ""  # the name of the SAFE credential used
    # the node's user name or password reached the login of whatever is behind the line. A serial
    # line shows its name only after the login, so on a wrong line this is true (ADR-094/095).
    credentials_sent: bool = False


async def run_keys(
    db: AsyncSession,
    settings: Settings,
    node: Node,
    spec: CliSpec,
    keys: list[str],
    *,
    actor: Actor | None = None,
) -> ConsoleRun:
    """One session through the node's console line running ``keys`` (each authorized for ``live``).

    Never raises for a failed line: the result says why. Raises ``ConsoleNotConfiguredError`` /
    ``CliRefusedError`` before any connection. When the prompt proved the node, its name, line and
    time are kept in ``node.attrs['console_identity']`` (the caller commits)."""
    if node.console_server_id is None or node.console_port is None:
        raise ConsoleNotConfiguredError("El nodo no tiene una línea de consola SAFE asignada.")
    server = await db.get(ConsoleServer, node.console_server_id)
    if server is None:
        raise ConsoleNotConfiguredError("El servidor de consolas del nodo ya no existe.")
    for key in keys:
        spec.check_use(key, "live")
    box = SecretBox(settings.secret_key)
    port = int(node.console_port)
    via = via_words(server, port)
    server_login: tuple[str, str] | None = None
    if server.method == "ssh":
        cred = await db.get(CliCredential, server.credential_id) if server.credential_id else None
        if cred is None:
            raise ConsoleNotConfiguredError(
                "El servidor de consolas por SSH no tiene credencial de acceso."
            )
        server_login = _secret(box, cred)
    safe = (
        await db.get(CliCredential, node.console_credential_id)
        if node.console_credential_id
        else None
    )
    if safe is None:
        raise ConsoleNotConfiguredError(
            "El nodo no tiene una credencial asignada a su acceso SAFE (las de gestión no se usan "
            "por la consola)."
        )
    username, password = _secret(box, safe)
    hostkeys = await ssh_hostkeys.load_check(db, node)
    names = expected_names(node)
    proven: list[str] = []
    prove = identity_check(names)

    def check(text: str) -> None:
        prove(text)  # raises when the prompt is not the node's
        proven.append(_prompt_line(text))

    host = server.host
    commands = {k: spec.allowed[k].command for k in keys}
    outputs: dict[str, str] = {}
    started = time.monotonic()

    async def open_line() -> Transport:
        if server.method == "ssh":
            assert server_login is not None  # noqa: S101
            return await SshTransport.open(
                host, port, server_login[0], server_login[1], settings.cli_connect_timeout_s,
                hostkeys,
            )  # fmt: skip
        return await TelnetTransport.open(host, port, settings.cli_connect_timeout_s)

    kind, error, seen = "", "", ""
    sent = False
    try:
        async with service.session_slots(node.id, settings), line_lock(db, host, port, LINE_WAIT_S):
            transport = await open_line()
            session = CliSession(
                transport,
                spec,
                command_timeout=settings.cli_command_timeout_s,
                login_timeout=settings.cli_connect_timeout_s,
            )
            try:
                try:
                    await session.login(username, password, telnet=True, wake=True, on_prompt=check)
                finally:
                    sent = session.sent_credentials
            except CliAuthError:
                await transport.close()
                kind = "auth_rejected"
                error = (
                    f"la línea rechazó la credencial SAFE «{safe.name}»; no se prueba ninguna otra"
                )
            except ConsoleIdentityError:
                await transport.close()  # no «quit» into a line that is not the node's
                raise
            except CliError:
                await transport.close()
                # A device of another family never matches this profile's prompt: the login only
                # times out. If what it showed is an exec prompt of somebody else, say so.
                shown = _prompt_line(session.last_text)
                if _LOOKS_LIKE_PROMPT.search(shown) and not names_match(shown, names):
                    raise ConsoleIdentityError(
                        "la línea no responde el equipo esperado", shown[:80]
                    ) from None
                raise
            else:
                try:
                    for key in keys:
                        outputs[key] = await session.run(key)
                finally:
                    await session.close(LINE_SETTLE_S)
    except LineBusyError as exc:
        kind, error = "busy", str(exc)
    except ConsoleIdentityError as exc:
        kind, error, seen = "identity", str(exc), exc.seen
    except CliHostKeyError as exc:
        kind, error = f"hostkey_{exc.kind}", str(exc)
    except Exception as exc:  # asyncssh errors etc.: never leak a stack trace
        kind, error = classify(exc)
    ok = not kind and len(outputs) == len(keys)
    if not ok and not kind:
        kind, error = "error", "el equipo no devolvió todas las salidas"
    verified_at = datetime.now(UTC) if proven else None
    if verified_at is not None:
        node.attrs = {
            **(node.attrs or {}),
            "console_identity": {
                "at": verified_at.isoformat(),
                "line": port,
                "server": server.name,
                "prompt": proven[-1][:80],
            },
        }
    seconds = round(time.monotonic() - started, 2)
    if hostkeys.events and db.bind is not None:
        factory = async_sessionmaker(db.bind, expire_on_commit=False)
        wanted = await ssh_hostkeys.persist(factory, node.id, hostkeys.events)
        await hostkey_alerts.open_alerts(factory, wanted)
    await record(
        db,
        actor or Actor(None, "sistema"),
        "console.read",
        object_type="node",
        object_id=node.id,
        summary=f"{node.mgmt_ip} · {via}: {', '.join(commands.values())} -> "
        f"{'ok' if ok else (kind or 'error')}",
        after={
            "console_server": server.name,
            "line": port,
            "method": server.method,
            "credential_set": safe.name,
            "keys": keys,
            "ok": ok,
            "kind": kind,
            "seconds": seconds,
        },
    )
    log.info("console_read", node_id=node.id, ok=ok, kind=kind, line=port)
    return ConsoleRun(
        ok, via, outputs, commands, kind, error, seen, verified_at,
        proven[-1][:80] if proven else "", seconds, safe.name, sent,
    )  # fmt: skip


def _live_key(spec: CliSpec, metric: str) -> str:
    key = next(
        (
            k
            for k, item in spec.allowed.items()
            if item.value is not None
            and item.value.metric == metric
            and "live" in item.resolved_uses
        ),
        None,
    )
    if key is None:
        raise CliRefusedError(f"el perfil del equipo no tiene una lectura «{metric}» autorizada")
    return key


async def read_metric(
    db: AsyncSession,
    settings: Settings,
    node: Node,
    spec: CliSpec,
    metric: str,
    *,
    actor: Actor | None = None,
) -> ConsoleRead:
    """One numeric reading through the node's line: ``run_keys`` with the profile's key for it."""
    key = _live_key(spec, metric)
    item = spec.allowed[key]
    assert item.value is not None  # noqa: S101 - validated with the profile
    label, unit = item.value.label, item.value.unit
    run = await run_keys(db, settings, node, spec, [key], actor=actor)

    def made(ok: bool, **more: Any) -> ConsoleRead:
        return ConsoleRead(ok, metric, label, unit, via=run.via, command=item.command, **more)

    if not run.ok:
        return made(False, error=run.error, kind=run.kind, seen=run.seen)
    number = item.value.extract(run.outputs[key])
    if number is None:
        return made(False, error="la salida del equipo no trae el valor esperado")
    return made(True, value=number, at=datetime.now(UTC))


__all__ = [
    "ConsoleNotConfiguredError",
    "ConsoleRead",
    "ConsoleRun",
    "expected_names",
    "identity_check",
    "read_metric",
    "run_keys",
    "via_words",
]
