"""CLI transports (ADR-033 D5): SSH with ``asyncssh`` and a minimal Telnet client of our own.

Both expose the same tiny async interface, so the session logic is written once. A transport only
moves text; what may be sent is decided by the guard in ``core.cli_spec`` (called by the session).
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Protocol

import asyncssh

from ztnms.modules.cli.errors import CliAuthError

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
T_ECHO, T_SGA = 1, 3


class Transport(Protocol):
    eol: str

    async def read(self, wait_s: float) -> str:
        """Text received within ``wait_s`` ("" if none). Raises EOFError when the peer closed."""

    async def write(self, data: str) -> None: ...

    async def close(self) -> None: ...


class SshTransport:
    """Password login and an interactive shell (a PTY, as a terminal would)."""

    eol = "\r"

    def __init__(self, conn: asyncssh.SSHClientConnection, proc: asyncssh.SSHClientProcess[str]):
        self._conn = conn
        self._proc = proc

    @classmethod
    async def open(
        cls, host: str, port: int, username: str, password: str, wait_s: float
    ) -> SshTransport:
        # Host keys are not verified in M5 (lab and management networks, ADR-033); a known-hosts
        # store (trust on first use) is a planned hardening. Only password authentication is used.
        try:
            conn = await asyncio.wait_for(
                asyncssh.connect(
                    host,
                    port,
                    username=username,
                    password=password,
                    known_hosts=None,
                    client_keys=None,
                    agent_path=None,
                    preferred_auth=["password", "keyboard-interactive"],
                    login_timeout=wait_s,
                ),
                wait_s + 2,
            )
        except asyncssh.PermissionDenied:
            raise CliAuthError("autenticación rechazada") from None
        proc = await conn.create_process(term_type="vt100", term_size=(200, 50), encoding="utf-8")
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
        with contextlib.suppress(ConnectionError):
            await self._proc.stdin.drain()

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
        with contextlib.suppress(ConnectionError):
            await self._w.drain()

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            self._w.close()
            await asyncio.wait_for(self._w.wait_closed(), 3)
