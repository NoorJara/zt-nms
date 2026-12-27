"""CLI transports (ADR-033 D5): SSH with ``asyncssh`` and a minimal Telnet client of our own.

Both expose the same tiny async interface, so the session logic is written once. A transport only
moves text; what may be sent is decided by the guard in ``core.cli_spec`` (called by the session).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

import asyncssh

from ztnms.core.ssh_hostkeys import HostKeyCheck, HostKeyEvent
from ztnms.modules.cli.errors import CliAuthError, CliError, CliHostKeyError, CliWithdrawnError

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
T_ECHO, T_SGA = 1, 3


class Transport(Protocol):
    eol: str

    async def read(self, wait_s: float) -> str:
        """Text received within ``wait_s`` ("" if none). Raises EOFError when the peer closed."""

    async def write(self, data: str) -> None: ...

    def write_secret(self, data: str) -> None:
        """Write a credential so that it has left this process on return, or not at all. It does
        not yield: the caller holds what authorizes it. Raises ``CliWithdrawnError``."""

    async def close(self) -> None: ...


async def _verify_identity(
    host: str, port: int, wait_s: float, check: HostKeyCheck
) -> asyncssh.SSHKey:
    """The device's host key, read WITHOUT authenticating, and the verdict on it: only a key whose
    fingerprint was verified lets the login go on."""
    wanted = check.key_types(port)
    try:
        key = await asyncio.wait_for(
            asyncssh.get_server_host_key(
                host, port, server_host_key_algs=wanted or (), config=None
            ),
            wait_s + 2,
        )
    except asyncssh.KeyExchangeFailed:
        if not wanted:
            raise CliError("no se pudo negociar la clave del equipo") from None
        event = HostKeyEvent("changed", host, port, scope=check.scope)
        check.events.append(event)
        raise CliHostKeyError(
            "changed", "el equipo ya no ofrece el tipo de clave SSH verificado", event
        ) from None
    except (asyncssh.Error, OSError, TimeoutError) as exc:
        raise CliError(f"no se pudo leer la clave del equipo: {type(exc).__name__}") from None
    if key is None:
        raise CliError("el equipo no presentó una clave SSH")
    fingerprint = key.get_fingerprint("sha256")
    verdict = check.decide(port, fingerprint)
    if verdict == "trusted":
        return key
    event = HostKeyEvent(
        verdict, host, port, key.algorithm.decode(), fingerprint,
        key.export_public_key("openssh").decode().strip(), check.scope,
    )  # fmt: skip
    check.events.append(event)
    shown = (
        "la clave SSH del equipo cambió respecto de la verificada"
        if verdict == "changed"
        else ("la identidad SSH del equipo no está verificada")
    )
    raise CliHostKeyError(verdict, f"{shown} ({fingerprint}); no se enviaron credenciales", event)


QUEUED = (
    "La sesión no podía entregar la contraseña en ese momento (habría quedado en cola): se cortó "
    "la sesión sin enviarla."
)
REKEYING = "El equipo estaba renegociando las claves de la sesión SSH: no se envió la contraseña."


def _exchanging_keys(conn: asyncssh.SSHClientConnection) -> bool:
    """A key exchange is under way, so a packet written now would wait in a queue (asyncssh
    2.24.1, pinned: there is no public way to ask; test_cli_consent drives a real exchange)."""
    return conn._kex is not None or not conn._kex_complete


def _unsent(conn: asyncssh.SSHClientConnection, channel: Any) -> bool:
    """Something this session wrote is still waiting inside the process: for the channel window,
    for a key exchange or for the socket."""
    transport = conn._transport
    return bool(
        transport is None
        or _exchanging_keys(conn)
        or channel._send_buf
        or conn._deferred_packets
        or transport.get_write_buffer_size()
    )


def _login_unsent(conn: asyncssh.SSHClientConnection) -> bool:
    """During authentication, with no channel yet. A connection already torn down keeps nothing."""
    transport = conn._transport
    return transport is not None and bool(
        _exchanging_keys(conn) or transport.get_write_buffer_size()
    )


def _abort(conn: asyncssh.SSHClientConnection) -> None:
    """Drop the connection and everything queued in it."""
    transport = conn._transport
    if transport is not None:
        transport.abort()
    conn.abort()


class SshTransport:
    """Password login and an interactive shell (a PTY, as a terminal would)."""

    eol = "\r"

    def __init__(self, conn: asyncssh.SSHClientConnection, proc: asyncssh.SSHClientProcess[str]):
        self._conn = conn
        self._proc = proc

    @classmethod
    async def open(
        cls,
        host: str,
        port: int,
        username: str,
        password: str,
        wait_s: float,
        check: HostKeyCheck,
        before_password: Callable[[str], AbstractAsyncContextManager[None]],
    ) -> SshTransport:
        """Verify WHO the device is, then log in. Two handshakes: the first one only reads the
        host key (no credential is sent); the second one is pinned to exactly that key, so a key
        that changes between them stops the session before the authentication as well."""
        pinned = await _verify_identity(host, port, wait_s, check)
        algorithm = pinned.algorithm.decode()
        fingerprint = pinned.get_fingerprint("sha256")
        withdrawn: list[CliWithdrawnError] = []
        releases: list[asyncio.Task[Any]] = []
        made: list[asyncssh.SSHClientConnection] = []

        class Client(asyncssh.SSHClient):
            def connection_made(self, conn: asyncssh.SSHClientConnection) -> None:
                made.append(conn)

        async def release(held: AbstractAsyncContextManager[None]) -> None:
            """Runs right after the password was written, with the lock still held: what is
            still inside the process now would leave without it, so it is dropped."""
            if made and _login_unsent(made[-1]):
                withdrawn.append(CliWithdrawnError(QUEUED))
                _abort(made[-1])  # before any await
            await held.__aexit__(None, None, None)

        async def secret() -> str | None:
            """asyncssh asks for it and writes it without giving up the loop in between (both
            password and keyboard-interactive), so a release scheduled here runs after the
            write (test_cli_consent checks it)."""
            held = before_password(fingerprint)
            try:
                await held.__aenter__()
            except CliWithdrawnError as exc:
                withdrawn.append(exc)
                return None
            if not made or _exchanging_keys(made[-1]):
                # asyncssh would queue the password and send it after the lock is gone
                releases.append(asyncio.ensure_future(held.__aexit__(None, None, None)))
                withdrawn.append(CliWithdrawnError(REKEYING))
                return None
            releases.append(asyncio.ensure_future(release(held)))
            return password

        try:
            conn = await asyncio.wait_for(
                asyncssh.connect(
                    host,
                    port,
                    username=username,
                    password=secret,
                    known_hosts=([pinned], [], []),
                    server_host_key_algs=[algorithm],
                    # no local ssh_config: a ProxyJump/ProxyCommand would put a second queue
                    # between the password and the device, out of sight of _login_unsent
                    config=None,
                    client_keys=None,
                    agent_path=None,
                    client_factory=Client,
                    preferred_auth=["password", "keyboard-interactive"],
                    login_timeout=wait_s,
                ),
                wait_s + 2,
            )
        except asyncssh.HostKeyNotVerifiable:
            event = HostKeyEvent("unstable", host, port, algorithm, scope=check.scope)
            check.events.append(event)
            raise CliHostKeyError(
                "unstable", "la clave SSH del equipo cambió durante la conexión", event
            ) from None
        except asyncssh.PermissionDenied:
            if withdrawn:
                raise withdrawn[0] from None
            raise CliAuthError("autenticación rechazada") from None
        except Exception:
            if withdrawn:  # whatever happened after the refusal, the refusal is the reason
                raise withdrawn[0] from None
            raise
        finally:
            for pending in releases:
                await pending
        if withdrawn:  # an aborted connection may still be handed back as established
            conn.close()
            raise withdrawn[0]
        try:
            proc = await conn.create_process(
                term_type="vt100", term_size=(200, 50), encoding="utf-8"
            )
        except BaseException:  # a cancellation too: never leave the connection behind
            conn.close()
            raise
        return cls(conn, proc)

    async def read(self, wait_s: float) -> str:
        try:
            data = await asyncio.wait_for(self._proc.stdout.read(65536), wait_s)
        except TimeoutError:
            return ""
        except (asyncssh.Error, ConnectionError, OSError):
            raise EOFError from None
        if not data:
            raise EOFError
        return data

    async def write(self, data: str) -> None:
        self._proc.stdin.write(data)
        try:
            await self._proc.stdin.drain()
        except ConnectionError:
            self.broken = True  # what was written may never have arrived

    def write_secret(self, data: str) -> None:
        channel = self._proc.channel
        # a window too small would let only part of it out and keep the rest
        if _unsent(self._conn, channel) or channel._send_window < len(data.encode()):
            self.broken = True
            _abort(self._conn)
            raise CliWithdrawnError(QUEUED)
        self._proc.stdin.write(data)
        if _unsent(self._conn, channel):
            self.broken = True
            _abort(self._conn)  # before yielding: what is queued never leaves
            raise CliWithdrawnError(QUEUED)

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            self._proc.close()
            self._conn.close()
            await asyncio.wait_for(self._conn.wait_closed(), 3)


class TelnetTransport:
    """Minimal Telnet: accepts the server's ECHO and SGA, refuses every other option."""

    eol = "\r\n"

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._r = reader
        self._w = writer
        self._pending = b""

    @classmethod
    async def open(cls, host: str, port: int, wait_s: float) -> TelnetTransport:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), wait_s)
        return cls(reader, writer)

    async def read(self, wait_s: float) -> str:
        try:
            chunk = await asyncio.wait_for(self._r.read(65536), wait_s)
        except TimeoutError:
            return ""
        except (ConnectionError, OSError):
            raise EOFError from None
        if not chunk:
            raise EOFError
        data = self._pending + chunk
        out = bytearray()
        i = 0
        while i < len(data):
            b = data[i]
            if b != IAC:
                out.append(b)
                i += 1
                continue
            if i + 1 >= len(data):
                break
            cmd = data[i + 1]
            if cmd in (DO, DONT, WILL, WONT):
                if i + 2 >= len(data):
                    break
                opt = data[i + 2]
                if cmd == WILL:
                    self._w.write(bytes([IAC, DO if opt in (T_ECHO, T_SGA) else DONT, opt]))
                elif cmd == DO:
                    self._w.write(bytes([IAC, WONT, opt]))
                i += 3
            elif cmd == SB:
                end = data.find(bytes([IAC, SE]), i)
                if end < 0:
                    break
                i = end + 2
            elif cmd == IAC:
                out.append(IAC)
                i += 2
            else:
                i += 2
        self._pending = data[i:]
        return bytes(out).decode("utf-8", "replace")

    async def write(self, data: str) -> None:
        self._w.write(data.encode("utf-8").replace(b"\xff", b"\xff\xff"))
        try:
            await self._w.drain()
        except ConnectionError:
            self.broken = True

    def write_secret(self, data: str) -> None:
        transport = self._w.transport
        if transport.is_closing() or transport.get_write_buffer_size():
            transport.abort()
            raise CliWithdrawnError(QUEUED)
        self._w.write(data.encode())
        if transport.get_write_buffer_size():  # the socket did not take it all
            transport.abort()
            raise CliWithdrawnError(QUEUED)

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            self._w.close()
            await asyncio.wait_for(self._w.wait_closed(), 3)
