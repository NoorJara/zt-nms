"""Run allowed commands on a node: limits, session, audit (ADR-011, ADR-029, ADR-033 D3).

The entry point takes command KEYS of the node's profile, never text. ``interface`` parameters must
be interfaces of that very node (from the inventory). Concurrency is bounded per node and globally
(``ZTNMS_CLI_PER_NODE``, ``ZTNMS_CLI_MAX_SESSIONS``).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import ssh_hostkeys
from ztnms.core.audit import Actor, record
from ztnms.core.cli_spec import CliRefusedError, CliSpec, build_command
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.models import Node, NodeComponent
from ztnms.core.ssh_hostkeys import HostKeyCheck
from ztnms.modules.cli import consent, hostkey_alerts, reach
from ztnms.modules.cli.access import (
    TELNET_NOT_AUTHORIZED,
    ClearTextNotAuthorizedError,
    CliAccess,
    CliNotConfiguredError,
    resolve_accesses,
)
from ztnms.modules.cli.errors import CliAuthError, CliError, CliHostKeyError, CliWithdrawnError
from ztnms.modules.cli.session import CliSession
from ztnms.modules.cli.transport import SshTransport, TelnetTransport, Transport

log = structlog.get_logger()


@dataclass(frozen=True, slots=True)
class CommandResult:
    key: str
    command: str
    ok: bool
    output: str = ""
    error: str = ""
    seconds: float = 0.0
    # why there is no output: "hostkey_*" (identity not verified), "auth" (credential rejected),
    # "unreachable" (no session); "" otherwise
    kind: str = ""
    opened: bool = False  # the login worked, whatever happened to the command afterwards


class _Limits:
    """Process-wide semaphores, created lazily inside the running loop."""

    def __init__(self) -> None:
        self._global: asyncio.Semaphore | None = None
        self._global_size = 0
        self._nodes: dict[int, asyncio.Semaphore] = {}

    def global_sem(self, size: int) -> asyncio.Semaphore:
        if self._global is None or self._global_size != size:
            self._global, self._global_size = asyncio.Semaphore(size), size
        return self._global

    def node_sem(self, node_id: int, size: int) -> asyncio.Semaphore:
        return self._nodes.setdefault(node_id, asyncio.Semaphore(size))


_LIMITS = _Limits()


class SlotsBusyError(Exception):
    """No CLI session slot became free in time."""


@contextlib.asynccontextmanager
async def session_slots(node_id: int, settings: Settings, wait_s: float) -> AsyncIterator[None]:
    """The per-node and global CLI session limits, for sessions opened outside ``execute``."""
    held: list[asyncio.Semaphore] = []
    try:
        try:
            async with asyncio.timeout(wait_s):
                for sem in (
                    _LIMITS.node_sem(node_id, settings.cli_per_node),
                    _LIMITS.global_sem(settings.cli_max_sessions),
                ):
                    await sem.acquire()
                    held.append(sem)
        except TimeoutError:
            raise SlotsBusyError("zt-nms ya tiene el máximo de sesiones CLI abiertas") from None
        yield
    finally:
        for sem in held:
            sem.release()


def reset_limits() -> None:
    """For tests: forget semaphores bound to a closed event loop."""
    global _LIMITS
    _LIMITS = _Limits()


async def interface_names(db: AsyncSession, node_id: int) -> set[str]:
    rows = await db.execute(
        select(NodeComponent.key, NodeComponent.name).where(
            NodeComponent.node_id == node_id,
            NodeComponent.kind == "interface",
            NodeComponent.valid_to.is_(None),
        )
    )
    names: set[str] = set()
    for key, name in rows.all():
        names.update(v for v in (key, name) if v)
    return names


def _prompted(session: CliSession | None) -> bool:
    return session is not None and session.logged_in


def _failure(opened: bool, exc: Exception) -> str:
    """Why no session came to be: the credential was rejected, or no session could be opened."""
    if isinstance(exc, CliAuthError):
        return reach.AUTH
    return "" if opened else reach.UNREACHABLE


WITHDRAWN = (
    "La autorización o la configuración cambió mientras la conexión esperaba: no se envió la "
    "contraseña."
)


async def _still_allowed(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    node_id: int,
    host: str,
    used: CliAccess,
    fingerprint: str | None,
) -> None:
    """Read again, right before the password leaves, everything that allowed this session."""
    try:
        async with asyncio.timeout(10), factory() as db:
            node = await db.get(Node, node_id)
            if node is None or str(node.mgmt_ip) != host:
                raise CliWithdrawnError(WITHDRAWN)
            current = await resolve_accesses(db, SecretBox(settings.secret_key), node)
            if _identity(used) not in [_identity(a) for a in current]:
                raise CliWithdrawnError(WITHDRAWN)
            if used.method == "telnet":
                binding = await consent.current_binding(db, node, consent.TELNET)
                if binding is None or not await consent.granted(
                    db, node.id, consent.TELNET, binding
                ):
                    raise CliWithdrawnError(WITHDRAWN)
            else:
                check = await ssh_hostkeys.load_check(db, node)
                if fingerprint not in check.trusted.get(used.port, {}):
                    raise CliWithdrawnError(WITHDRAWN)
    except CliWithdrawnError:
        raise
    except Exception as exc:  # when in doubt, the password stays here
        log.warning("cli_recheck_failed", node_id=node_id, error=type(exc).__name__)
        raise CliWithdrawnError(
            "No se pudo comprobar que el envío sigue autorizado: no se envió la contraseña."
        ) from None


def _identity(access: CliAccess) -> tuple[object, ...]:
    return access.method, access.port, access.credential_id, access.username, access.digest


async def _open(
    access: CliAccess,
    settings: Settings,
    host: str,
    check: HostKeyCheck,
    before_password: Callable[[str], Awaitable[None]],
) -> Transport:
    if access.method == "ssh":
        return await SshTransport.open(
            host, access.port, access.username, access.password, settings.cli_connect_timeout_s,
            check,
            before_password,
        )  # fmt: skip
    return await TelnetTransport.open(host, access.port, settings.cli_connect_timeout_s)


async def check_params(
    db: AsyncSession,
    spec: CliSpec,
    node: Node,
    key: str,
    params: Mapping[str, str] | None,
) -> None:
    """Interface parameters must be interfaces of THIS node (no free text)."""
    item = spec.allowed.get(key)
    if item is None:
        raise CliRefusedError(f"command key {key!r} is not in the allowed list")
    if "interface" in item.params.values():
        known = await interface_names(db, node.id)
        for name, ptype in item.params.items():
            if ptype == "interface" and (params or {}).get(name) not in known:
                raise CliRefusedError(f"{name!r} is not an interface of this node")


@dataclass(frozen=True, slots=True)
class Prepared:
    """Everything a run needs from the database, resolved up front so the network part holds no
    database connection while it waits for the device."""

    node_id: int
    host: str
    spec: CliSpec
    plan: list[tuple[str, str]]  # (key, command line)
    params: Mapping[str, Mapping[str, str]]
    accesses: list[CliAccess]
    hostkeys: HostKeyCheck
    stamp: dict[str, object]  # what this attempt runs with (reach.stamp)
    started: datetime
    factory: async_sessionmaker[AsyncSession]  # for the check before the password


async def prepare(
    db: AsyncSession,
    settings: Settings,
    node: Node,
    spec: CliSpec,
    keys: Sequence[str],
    *,
    use: str,
    params: Mapping[str, Mapping[str, str]] | None = None,
) -> Prepared:
    """The database half of a run: validate every key against the profile AND against what it is
    authorized for (``use``: console, item or discovery), every parameter against the node's own
    inventory, and resolve the credentials. Raises ``CliNotConfiguredError`` /
    ``CliRefusedError`` before the network is touched: a refused key never opens a connection."""
    params = params or {}
    plan: list[tuple[str, str]] = []
    for key in keys:
        spec.check_use(key, use)
        await check_params(db, spec, node, key, params.get(key))
        plan.append((key, build_command(spec, key, dict(params.get(key) or {}))))
    accesses = await resolve_accesses(db, SecretBox(settings.secret_key), node)
    hostkeys = await ssh_hostkeys.load_check(db, node)
    first = accesses[0]
    if db.bind is None:
        raise CliNotConfiguredError("Sin conexión a la base para comprobar la autorización.")
    factory = async_sessionmaker(db.bind, expire_on_commit=False)
    if first.method == "telnet":
        binding = consent.telnet_binding(
            str(node.mgmt_ip), first.port, [a.credential_id for a in accesses]
        )
        if await consent.granted(db, node.id, consent.TELNET, binding) is None:
            raise ClearTextNotAuthorizedError(TELNET_NOT_AUTHORIZED)
    used = reach.stamp(
        str(node.mgmt_ip), first.method, first.port,
        [(a.credential_id, a.digest) for a in accesses if a.credential_id is not None],
        hostkeys.trusted.get(first.port, {}),
    )  # fmt: skip
    return Prepared(
        node.id,
        str(node.mgmt_ip),
        spec,
        plan,
        params,
        accesses,
        hostkeys,
        used,
        datetime.now(UTC),
        factory,
    )


async def execute(prep: Prepared, settings: Settings) -> tuple[list[CommandResult], CliAccess]:
    """The network half: ONE session, no database. Never raises for a failed command."""
    spec, plan, params, accesses, host = prep.spec, prep.plan, prep.params, prep.accesses, prep.host
    access = accesses[0]
    results: list[CommandResult] = []
    async with (
        _LIMITS.node_sem(prep.node_id, settings.cli_per_node),
        _LIMITS.global_sem(settings.cli_max_sessions),
    ):
        session: CliSession | None = None
        opened = False  # the device showed its prompt, even if preparing the session then failed
        try:
            for candidate in accesses:
                seen: list[str] = []  # the SSH key this attempt authenticated against

                async def allowed(
                    fingerprint: str | None = None,
                    *,
                    used: CliAccess = candidate,
                    seen: list[str] = seen,
                ) -> None:
                    if fingerprint is not None:
                        seen.append(fingerprint)
                    await _still_allowed(
                        prep.factory, settings, prep.node_id, host, used,
                        seen[-1] if seen else None,
                    )  # fmt: skip

                try:
                    transport = await _open(candidate, settings, host, prep.hostkeys, allowed)
                    session = CliSession(
                        transport,
                        spec,
                        command_timeout=settings.cli_command_timeout_s,
                        login_timeout=settings.cli_connect_timeout_s,
                    )
                    await session.login(
                        candidate.username,
                        candidate.password,
                        telnet=candidate.method == "telnet",
                        before_send=allowed,
                    )
                    access = candidate
                    break
                except CliAuthError:
                    # Wrong set for this device: close and try the next one (fallback, ADR-034).
                    if session is not None:
                        await session.close()
                        session = None
                    continue
            else:
                raise CliAuthError(
                    f"autenticación rechazada con {len(accesses)} credencial(es): "
                    + ", ".join(a.credential_name for a in accesses)
                )
            assert session is not None  # noqa: S101 - set when the loop broke out
            for key, command in plan:
                started = time.monotonic()
                try:
                    out = await session.run(key, dict(params.get(key) or {}))
                    results.append(
                        CommandResult(key, command, True, out, seconds=time.monotonic() - started)
                    )
                except CliError as exc:
                    results.append(CommandResult(key, command, False, error=str(exc)))
                    break  # the session state is unknown after a timeout
        except CliRefusedError as exc:
            results.append(CommandResult("", "", False, error=str(exc)))
        except CliWithdrawnError as exc:
            results = [
                CommandResult(k, c, False, error=str(exc), kind="withdrawn") for k, c in plan
            ]
        except CliHostKeyError as exc:
            # the identity is not verified: nothing was sent, and NO other credential is tried
            results = [
                CommandResult(k, c, False, error=str(exc), kind=f"hostkey_{exc.kind}")
                for k, c in plan
            ]
        except (CliError, OSError, TimeoutError, EOFError, ConnectionError) as exc:
            error = str(exc) or type(exc).__name__
            kind = _failure(_prompted(session), exc)
            results = [CommandResult(k, c, False, error=error, kind=kind) for k, c in plan]
        except Exception as exc:  # asyncssh errors etc.: never leak a stack trace to the web
            kind = _failure(_prompted(session), exc)
            results = [
                CommandResult(k, c, False, error=type(exc).__name__, kind=kind) for k, c in plan
            ]
        finally:
            opened = _prompted(session)
            if session is not None:
                await session.close()
    if opened:
        results = [replace(r, opened=True) for r in results]
    return results, access


async def finish(factory: async_sessionmaker[AsyncSession], prep: Prepared) -> None:
    """What a run leaves behind besides its results: the host keys it observed that someone must
    verify (pending), the events and, for a key that changed, the alert. Its own transaction."""
    wanted = await ssh_hostkeys.persist(factory, prep.node_id, prep.hostkeys.events)
    await hostkey_alerts.open_alerts(factory, wanted)


async def note_outcome(
    factory: async_sessionmaker[AsyncSession], prep: Prepared, results: Sequence[CommandResult]
) -> None:
    """Remember for the CLI list how this attempt to open a session went."""
    if not results:
        return
    first = results[0]
    if any(r.ok or r.opened for r in results):
        outcome = reach.OK
    elif first.kind in (reach.AUTH, reach.UNREACHABLE):
        outcome = first.kind
    elif first.kind in ("hostkey_changed", "hostkey_unstable"):
        outcome = reach.HOSTKEY
    else:
        return
    await reach.remember(factory, prep.node_id, outcome, prep.stamp, prep.started)


async def _audit_now(
    factory: async_sessionmaker[AsyncSession] | None,
    db: AsyncSession,
    entry: Callable[[AsyncSession], Awaitable[None]],
) -> None:
    """The command already ran on the device: its audit entry is committed at once, in its own
    transaction, so nothing that happens to the caller afterwards can drop it. If that is not
    possible it goes with the caller's transaction, never nowhere."""
    if factory is not None:
        try:
            async with factory() as own:
                await entry(own)
                await own.commit()
            return
        except Exception as exc:
            log.warning("cli_audit_deferred", error=type(exc).__name__)
    await entry(db)


async def run_commands(
    db: AsyncSession,
    settings: Settings,
    node: Node,
    spec: CliSpec,
    keys: Sequence[str],
    *,
    use: str,
    params: Mapping[str, Mapping[str, str]] | None = None,
    actor: Actor | None = None,
    audit: bool = True,
) -> list[CommandResult]:
    """Run ``keys`` (in order) in ONE session. Never raises for a failed command: the result says
    why. Raises ``CliNotConfiguredError`` / ``CliRefusedError`` before touching the network."""
    prep = await prepare(db, settings, node, spec, keys, use=use, params=params)
    results, access = await execute(prep, settings)
    factory = None if db.bind is None else async_sessionmaker(db.bind, expire_on_commit=False)
    if factory is not None and prep.hostkeys.events:
        await finish(factory, prep)
    if audit:

        async def entry(session: AsyncSession) -> None:
            await record(
                session,
                actor or Actor(None, "sistema"),
                "cli.run",
                object_type="node",
                object_id=node.id,
                summary=f"{prep.host} ({access.method}): "
                + ", ".join(
                    f"{r.command or r.key} -> {'ok' if r.ok else 'error'}" for r in results
                ),
                after={
                    "commands": list(keys),
                    "transport": access.method,
                    "credential_set": access.credential_name,
                },
            )

        await _audit_now(factory, db, entry)
    if factory is not None:
        await note_outcome(factory, prep, results)  # after the audit entry, never instead of it
    log.info("cli_run", node_id=node.id, transport=access.method, commands=len(results))
    return results


__all__ = [
    "CliNotConfiguredError",
    "CliRefusedError",
    "CommandResult",
    "Prepared",
    "check_params",
    "execute",
    "finish",
    "interface_names",
    "note_outcome",
    "prepare",
    "reset_limits",
    "run_commands",
]
