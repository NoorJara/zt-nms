"""A read-only reading through a node's SAFE console line (ADR-094).

Used when the usual management path (SNMP, SSH on the management IP) does not answer. The path:

1. the node's console server, line (TCP port), SAFE credential and expected name come from the
   inventory; with the credential or the name missing nothing is opened. That one credential is the
   only one ever sent down the line (never the management chain), and a line takes one session at a
   time, whichever process asks, also while an earlier one may still be open (ADR-099);
2. zt-nms connects to that line: SSH (host key verified per node and line, as ADR-050) or reverse
   Telnet;
3. the line is woken with Enter and the host name of the first exec prompt is compared with the
   expected name (the node's discovered sysName, or the one an administrator set) BEFORE the first
   command is sent: another device's prompt stops the session, nothing is read;
4. only the profile's ``live`` command key is sent (the same gate as every CLI use), the number is
   taken from its output with the profile's regex, and the session is closed.

It never configures anything and never sends a free-text line.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import secrets
import time
import unicodedata
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

import structlog
from sqlalchemy import text as sql
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm.attributes import set_committed_value

from ztnms.core import console as console_inv
from ztnms.core import ssh_hostkeys
from ztnms.core.audit import Actor, record
from ztnms.core.cli_spec import CliRefusedError, CliSpec
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.models import CliCredential, ConsoleServer, Node
from ztnms.modules.cli import consent, gate, hostkey_alerts, service
from ztnms.modules.cli.access import credential_digest
from ztnms.modules.cli.errors import (
    CliAuthError,
    CliError,
    CliHostKeyError,
    CliWithdrawnError,
    ConsoleIdentityError,
    classify,
)
from ztnms.modules.cli.session import ANSI, CliSession
from ztnms.modules.cli.transport import SshTransport, TelnetTransport, Transport

log = structlog.get_logger()
LINE_WAIT_S = 60.0  # how long a second request waits for a busy line before giving up
# after «quit»: how long the line is still held waiting for it to show that the session ended
LINE_SETTLE_S = 10.0  # waiting for the line to show the session ended
LINE_HOLD_S = 600.0  # reservation when it never showed it (the usual idle timeout of a console)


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
    """What the device behind the line must call itself, exactly (``Node.console_reference``).
    Empty = there is no usable reference identity and the line is not opened."""
    name, _source, usable = node.console_reference
    return {name} if name and usable else set()


def missing_setup(node: Node) -> list[str]:
    """What keeps the line from being opened at all, in the operator's words."""
    out: list[str] = []
    if node.console_credential_id is None:
        out.append("Falta asignar credencial SAFE (las de gestión no se usan por la consola).")
    name, _source, usable = node.console_reference
    if name is None:
        out.append(
            "Pendiente de verificación: no hay identidad de referencia (nombre del nodo en "
            "inventario, sysName descubierto o nombre exacto en Avanzado)."
        )
    elif not usable:
        out.append(
            f"Pendiente de verificación: «{name}» no puede ser el nombre de un prompt; "
            "configure el nombre exacto en Avanzado."
        )
    return out


def _prompt_line(text: str) -> str:
    lines = [ln for ln in text.replace("\r", "").split("\n") if ln.strip()]
    return lines[-1].strip() if lines else ""


PROMPT_KEPT = 600  # a 255 character name inside the longest prompt shape fits whole


def clean_remote(text: str) -> str:
    """Text a device on a line sent, safe to store and show: no escape sequences, control
    characters or bidirectional marks."""
    plain = ANSI.sub("", text)
    return "".join(c for c in plain if unicodedata.category(c)[0] != "C").strip()[:PROMPT_KEPT]


# the shapes of an exec prompt, each with the host name as a whole: ``<name>`` (VRP),
# ``RP/0/RP0/CPU0:name#`` (IOS XR) and ``name#`` / ``name>``
_PROMPTS = (
    re.compile(r"<([^<>\s]+)>"),
    re.compile(r"RP/[^\s:]+:([^\s:#>]+)#"),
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
    return shown is not None and shown in names


def _code(char: str) -> str:
    return f"U+{ord(char):04X} {unicodedata.name(char, 'carácter sin nombre')}"


def why_different(expected: str, raw_prompt: str) -> str:
    """Why a prompt that may LOOK like the expected name is not it; "" when the difference is plain
    to the eye. ``raw_prompt`` is what the device sent, before cleaning."""
    hidden = [c for c in raw_prompt if unicodedata.category(c)[0] == "C" and c not in "\r\n"]
    if hidden:
        codes = ", ".join(dict.fromkeys(_code(c) for c in hidden))
        return f"El texto recibido trae caracteres invisibles que no se muestran: {codes}."
    cleaned = clean_remote(raw_prompt)
    seen = hostname_of(cleaned) or cleaned
    at = next(
        (i for i, (a, b) in enumerate(zip(expected, seen, strict=False)) if a != b),
        min(len(expected), len(seen)),
    )
    alike = (
        expected.casefold() == seen.casefold()
        or at >= 20
        or not (expected.isascii() and seen.isascii())
    )
    if not alike:
        return ""
    wanted = f"«{expected[at]}» ({_code(expected[at])})" if at < len(expected) else "el final"
    got = f"«{seen[at]}» ({_code(seen[at])})" if at < len(seen) else "el final"
    return (
        f"Difieren desde el carácter {at + 1}: se esperaba {wanted} y llegó {got} "
        f"({len(expected)} y {len(seen)} caracteres)."
    )


def mismatch_words(observed: str, expected: str, port: int) -> str:
    return (
        f"La consola respondió como {observed}. Se esperaba {expected}. "
        f"Revise la asignación o el cableado de la línea {port}"
    )


def identity_check(names: set[str]):  # type: ignore[no-untyped-def]
    """The ``on_prompt`` of the login: the host name of the prompt must BE the expected name,
    character by character; anything else is another device."""

    def check(text: str) -> None:
        prompt = _prompt_line(text)
        if not names:
            raise ConsoleIdentityError(
                "el nodo no tiene un nombre esperado con qué verificar la línea",
                clean_remote(prompt),
            )
        if not names_match(prompt, names):
            error = ConsoleIdentityError(
                "la línea no responde el equipo esperado", clean_remote(prompt)
            )
            error.raw = prompt
            raise error

    return check


@dataclass(slots=True)
class LineLease:
    may_remain: bool = False  # our session may still be open on the device behind the line


def line_key(host: str, port: int) -> str:
    return f"{host.lower()}:{port}"


async def finish_anyway[T](work: Coroutine[Any, Any, T]) -> T:
    """Run a cleanup to its end even if the caller is being cancelled, then pass that on."""
    task = asyncio.ensure_future(work)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled():
                break
            cancelled = True
        except Exception:
            break
    if cancelled:
        raise asyncio.CancelledError
    return task.result()


_CLAIM = sql(
    "INSERT INTO console_line (line_key, token, state, until) "
    "VALUES (:k, :t, 'active', clock_timestamp() + make_interval(secs => :s)) "
    "ON CONFLICT (line_key) DO UPDATE SET token = excluded.token, state = excluded.state, "
    "until = excluded.until WHERE console_line.until <= clock_timestamp() RETURNING token"
)


async def _free_line(engine: AsyncEngine, key: str, token: str, may_remain: bool) -> None:
    async with engine.begin() as conn:
        if may_remain:
            await conn.execute(
                sql(
                    "UPDATE console_line SET state = 'unconfirmed', until = clock_timestamp() + "
                    "make_interval(secs => :s) WHERE line_key = :k AND token = :t"
                ),
                {"k": key, "t": token, "s": LINE_HOLD_S},
            )
        else:
            await conn.execute(
                sql("DELETE FROM console_line WHERE line_key = :k AND token = :t"),
                {"k": key, "t": token},
            )


async def _keep_line(engine: AsyncEngine, key: str, token: str) -> None:
    while True:
        await asyncio.sleep(LINE_HOLD_S / 3)
        with contextlib.suppress(Exception):  # the next beat tries again
            async with engine.begin() as conn:
                await conn.execute(
                    sql(
                        "UPDATE console_line SET until = clock_timestamp() + "
                        "make_interval(secs => :s) WHERE line_key = :k AND token = :t"
                    ),
                    {"k": key, "t": token, "s": LINE_HOLD_S},
                )


@contextlib.asynccontextmanager
async def line_lease(
    db: AsyncSession, host: str, port: int, wait_s: float
) -> AsyncIterator[LineLease]:
    """One session per physical line, across processes (web and worker), kept as a row of
    ``console_line``: no connection is held while waiting or while talking to the line. The row of
    a session that may still be open (or of a process that died) stays for ``LINE_HOLD_S``."""
    engine = db.bind
    assert isinstance(engine, AsyncEngine)  # noqa: S101
    key, token = line_key(host, port), secrets.token_hex(16)
    deadline = time.monotonic() + wait_s
    lease = LineLease()
    try:
        while True:
            async with engine.begin() as conn:
                got = await conn.scalar(_CLAIM, {"k": key, "t": token, "s": LINE_HOLD_S})
                held = (
                    None
                    if got
                    else (
                        await conn.execute(
                            sql("SELECT state, until FROM console_line WHERE line_key = :k"),
                            {"k": key},
                        )
                    ).first()
                )
            if got:
                break
            if held is not None and held.state == "unconfirmed":
                raise LineBusyError(
                    "la sesión anterior de la línea no confirmó su cierre; sigue reservada hasta "
                    f"las {held.until.astimezone(UTC):%H:%M:%S} UTC"
                )
            if time.monotonic() >= deadline:
                raise LineBusyError("la línea está ocupada por otra sesión de zt-nms")
            await asyncio.sleep(0.2)
        beat = asyncio.create_task(_keep_line(engine, key, token))
        try:
            yield lease
        finally:
            beat.cancel()
    finally:
        await finish_anyway(_free_line(engine, key, token, lease.may_remain))


async def _end_session(
    transport: Transport, session: CliSession, lease: LineLease, verified: bool, rejected: bool
) -> None:
    """Close whatever was opened and say whether the device may still hold our session. «quit» only
    goes to a device proven to be the node's."""
    if verified:
        lease.may_remain = True  # until the line shows otherwise
        lease.may_remain = not await session.close(LINE_SETTLE_S)
    else:
        lease.may_remain = session.sent_credentials and not rejected
        await transport.close()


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
    why: str = ""  # why a name that looks like the expected one is not (identity)


async def _record_cancel(
    bind: Any, actor: Actor | None, node: Node, port: int, via: str, sent: bool, held: bool
) -> None:
    """A cancelled session leaves its trace in a transaction of its own."""
    async with async_sessionmaker(bind, expire_on_commit=False)() as db:
        await record(
            db, actor or Actor(None, "sistema"), "console.read", object_type="node",
            object_id=node.id, summary=f"{node.mgmt_ip} · {via}: cancelada",
            after={"line": port, "ok": False, "kind": "cancelled", "line_reserved": held,
                   "credentials_sent": sent},
        )  # fmt: skip
        await db.commit()
    log.info("console_cancelled", node_id=node.id, line=port, line_reserved=held)


def _line_gate(
    factory: async_sessionmaker[AsyncSession],
    node: Node,
    server: ConsoleServer,
    safe: CliCredential,
    server_cred: CliCredential | None,
) -> Callable[..., AbstractAsyncContextManager[None]]:
    """Reads again, right before a password goes down the line, what allowed this session, and
    keeps it from changing while it is written."""
    node_id, server_id, port = node.id, server.id, int(node.console_port or 0)
    binding = consent.safe_binding(node, server)
    credentials = [
        (c.id, credential_digest(c.username, c.secret_enc))
        for c in (safe, server_cred)
        if c is not None
    ]
    server_cred_id = server.credential_id
    seen: list[str] = []  # the console server's SSH key this session authenticated against

    async def check(db: AsyncSession) -> None:
        now_node = await db.get(Node, node_id)
        now_server = await db.get(ConsoleServer, server_id)
        if (
            now_node is None
            or now_server is None
            or consent.safe_binding(now_node, now_server) != binding
            or now_server.credential_id != server_cred_id
            or not await consent.granted(db, node_id, consent.SAFE, binding)
        ):
            raise CliWithdrawnError(gate.WITHDRAWN)
        for cred_id, digest in credentials:
            cred = await db.get(CliCredential, cred_id)
            if cred is None or digest != credential_digest(cred.username, cred.secret_enc):
                raise CliWithdrawnError(gate.WITHDRAWN)
        if seen:
            trusted = (await ssh_hostkeys.load_check(db, now_node, "console")).trusted.get(port, {})
            if seen[-1] not in trusted:
                raise CliWithdrawnError(gate.WITHDRAWN)

    def allowed(fingerprint: str | None = None) -> AbstractAsyncContextManager[None]:
        if fingerprint is not None:
            seen.append(fingerprint)
        return gate.holding(
            factory,
            check,
            node_id=node_id,
            credential_ids=[cred_id for cred_id, _ in credentials],
            consent_kind=consent.SAFE,
            server_id=server_id,
            ssh_port=port if seen else None,
        )

    return allowed


async def record_console_identity(db: AsyncSession, node: Node, identity: dict[str, Any]) -> bool:
    """Store the verified identity of the console line in ``node.attrs`` keeping the rest.

    The session waits for the line with the transaction closed, so ``node.attrs`` may be old by now
    (discovery, an import or the operator may have changed it). The merge is done by the database
    (``attrs || patch``) and only if the node still has this very line: a verification made for a
    line that was reassigned meanwhile is not recorded. Returns whether it was recorded.
    """
    found = await db.execute(
        sql(
            "UPDATE node SET attrs = coalesce(attrs, '{}'::jsonb) || "
            "jsonb_build_object('console_identity', CAST(:ident AS jsonb)) "
            "WHERE id = :id AND console_server_id IS NOT DISTINCT FROM :sid "
            "AND console_port IS NOT DISTINCT FROM :port RETURNING attrs"
        ),
        {
            "ident": json.dumps(identity),
            "id": node.id,
            "sid": node.console_server_id,
            "port": identity["line"],
        },
    )
    row = found.first()
    if row is None:
        return False
    set_committed_value(node, "attrs", row[0])  # what the database has now, not marked as changed
    return True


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
    time are kept in ``node.attrs['console_identity']``.

    COMMITS ``db`` before talking to the line and after auditing: call it with nothing of your
    own pending."""
    if node.console_server_id is None or node.console_port is None:
        raise ConsoleNotConfiguredError("El nodo no tiene una línea de consola SAFE asignada.")
    server = await db.get(ConsoleServer, node.console_server_id)
    if server is None:
        raise ConsoleNotConfiguredError("El servidor de consolas del nodo ya no existe.")
    for key in keys:
        spec.check_use(key, "live")
    shared = await console_inv.holders(db, server.host, int(node.console_port), except_node=node.id)
    if shared:
        who = ", ".join(str(n.shown_name or n.mgmt_ip) for n, _s in shared)
        raise ConsoleNotConfiguredError(
            f"Conflicto: esta línea ({server.host}:{node.console_port}) también está asignada a "
            f"{who}. No se abre hasta resolverlo en la ficha."
        )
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
    missing = missing_setup(node)
    if safe is None or missing:
        raise ConsoleNotConfiguredError(" ".join(missing) or "Falta asignar credencial SAFE.")
    binding = consent.safe_binding(node, server)
    if await consent.granted(db, node.id, consent.SAFE, binding) is None:
        raise ConsoleNotConfiguredError(
            "La línea de consola no está confirmada: un administrador debe confirmar en la ficha "
            "CLI que va a este nodo antes de enviarle la credencial."
        )
    username, password = _secret(box, safe)
    hostkeys = await ssh_hostkeys.load_check(db, node, "console")
    if db.bind is None:
        raise ConsoleNotConfiguredError("Sin conexión a la base para comprobar la autorización.")
    allowed = _line_gate(
        gate.sessions(cast(AsyncEngine, db.bind)), node, server, safe,
        await db.get(CliCredential, server.credential_id) if server.method == "ssh" else None,
    )  # fmt: skip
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
                allowed,
            )  # fmt: skip
        return await TelnetTransport.open(host, port, settings.cli_connect_timeout_s)

    kind, error, seen = "", "", ""
    sent = False
    held_line = False

    async def talk() -> None:
        nonlocal kind, error, sent, held_line
        async with (
            line_lease(db, host, port, LINE_WAIT_S) as lease,
            service.session_slots(node.id, settings, LINE_WAIT_S),
        ):
            transport = await open_line()
            session = CliSession(
                transport,
                spec,
                command_timeout=settings.cli_command_timeout_s,
                login_timeout=settings.cli_connect_timeout_s,
            )
            rejected = False
            try:
                try:
                    await session.login(
                        username,
                        password,
                        telnet=True,
                        wake=True,
                        on_prompt=check,
                        before_send=allowed,
                    )
                except CliAuthError:
                    rejected = True
                    kind = "auth_rejected"
                    error = (
                        f"la línea rechazó la credencial SAFE «{safe.name}»; "
                        "no se prueba ninguna otra"
                    )
                    return
                except (ConsoleIdentityError, CliWithdrawnError):
                    raise
                except CliError:
                    # A device of another family never matches this profile's prompt: the login only
                    # times out. If what it showed is an exec prompt of somebody else, say so.
                    shown = _prompt_line(session.last_text)
                    if _LOOKS_LIKE_PROMPT.search(shown) and not names_match(shown, names):
                        other = ConsoleIdentityError(
                            "la línea no responde el equipo esperado", clean_remote(shown)
                        )
                        other.raw = shown  # to explain invisible differences
                        raise other from None
                    raise
                for key in keys:
                    outputs[key] = await session.run(key)
            finally:
                sent = session.sent_credentials
                try:
                    await finish_anyway(
                        _end_session(transport, session, lease, bool(proven), rejected)
                    )
                finally:
                    held_line = lease.may_remain

    # nothing of the caller's transaction (or its pooled connection) waits for the line
    await db.commit()
    why = ""
    try:
        await talk()
    except asyncio.CancelledError:
        if db.bind is not None:
            await finish_anyway(_record_cancel(db.bind, actor, node, port, via, sent, held_line))
        raise
    except (LineBusyError, service.SlotsBusyError) as exc:
        kind, error = "busy", str(exc)
    except ConsoleIdentityError as exc:
        kind, seen = "identity", exc.seen
        observed = hostname_of(seen) or seen
        expected = " o ".join(sorted(names))
        error = mismatch_words(observed, expected, port)
        why = why_different(expected, exc.raw)
    except CliWithdrawnError as exc:
        kind, error = "withdrawn", str(exc)
    except CliHostKeyError as exc:
        kind, error = f"hostkey_{exc.kind}", str(exc)
    except Exception as exc:  # asyncssh errors etc.: never leak a stack trace
        kind, error = classify(exc)
    if held_line and kind:
        error += " (la línea queda reservada: la sesión puede seguir abierta en el equipo)"
    ok = not kind and len(outputs) == len(keys)
    if not ok and not kind:
        kind, error = "error", "el equipo no devolvió todas las salidas"
    verified_at = datetime.now(UTC) if proven else None
    if verified_at is not None:
        await record_console_identity(
            db,
            node,
            {
                "at": verified_at.isoformat(),
                "line": port,
                "server": server.name,
                "host": server.host,
                "method": server.method,
                "prompt": clean_remote(proven[-1]),
            },
        )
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
            "line_reserved": held_line,
            **(
                {"expected": " o ".join(sorted(names)), "observed": hostname_of(seen) or seen}
                if kind == "identity"
                else {}
            ),
        },
    )
    await db.commit()
    log.info("console_read", node_id=node.id, ok=ok, kind=kind, line=port)
    return ConsoleRun(
        ok, via, outputs, commands, kind, error, seen, verified_at,
        clean_remote(proven[-1]) if proven else "", seconds, safe.name, sent, why,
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
    "finish_anyway",
    "identity_check",
    "line_key",
    "line_lease",
    "missing_setup",
    "read_metric",
    "run_keys",
    "via_words",
]
