#!/usr/bin/env python3
"""zt-lab-console — a simulated console (terminal) server: one TCP port per serial line. LAB ONLY.

``console-lines.conf`` maps a port to a device and a method (``ssh``: the server authenticates the
client first; ``telnet``: a raw reverse-Telnet line, no login at the server). Behind each line the
device of ``console-devices.conf`` is LOGGED OUT, like a real serial line: it says nothing until
someone presses Enter, then asks user and password and shows its exec prompt. The device's CLI is
the one of ``fake_device`` (same personas, same synthetic outputs, same refusal log), so what
zt-nms sends is judged by the same rules as on the management network.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import itertools
import os
import subprocess
import sys
import time
from pathlib import Path

import asyncssh

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_device as fd

LINES = Path(os.environ.get("LINES_CONF", "/etc/zt-lab/console-lines.conf"))
DEVICES = Path(os.environ.get("CONSOLE_DEVICES_CONF", "/etc/zt-lab/console-devices.conf"))
KEYS = Path(os.environ.get("KEYS_DIR", "/keys"))
SERVER_USER = os.environ.get("CONSOLE_USER", "ztconsole")
SERVER_PASSWORD = os.environ.get("CONSOLE_PASSWORD", "zt-lab-console-pass")
LOG_DIR = Path(os.environ.get("LOG_DIR", "/var/log/zt-lab-cli"))


def load_devices() -> dict[str, fd.Device]:
    out: dict[str, fd.Device] = {}
    for line in DEVICES.read_text().splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        ip, persona, hostname, user, password = parts[:5]
        out[hostname] = fd.Device(ip, fd.PERSONAS[persona], hostname, user, password)
    return out


MGMT = Path(os.environ.get("CONSOLE_MGMT_CONF", "/etc/zt-lab/console-mgmt.conf"))


def load_mgmt() -> list[fd.Device]:
    """Devices that ALSO answer SSH/Telnet on a management IP of this container."""
    out: list[fd.Device] = []
    if not MGMT.is_file():
        return out
    for line in MGMT.read_text().splitlines():
        parts = line.split()
        if parts and not parts[0].startswith("#"):
            ip, persona, hostname, user, password = parts[:5]
            out.append(fd.Device(ip, fd.PERSONAS[persona], hostname, user, password))
    return out


def load_lines(devices: dict[str, fd.Device]) -> list[tuple[int, str, fd.Device]]:
    lines = []
    for raw in LINES.read_text().splitlines():
        parts = raw.split("#")[0].split()
        if len(parts) >= 3:
            lines.append((int(parts[0]), parts[1], devices[parts[2]]))
    return lines


SESSION: contextvars.ContextVar[str] = contextvars.ContextVar("session", default="")
_SESSIONS = itertools.count(1)


def new_session() -> None:
    SESSION.set(f"{os.getpid()}-{int(time.time())}-{next(_SESSIONS)}")


def note(port: int, what: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with (LOG_DIR / "console.log").open("a", encoding="utf-8") as fh:
        session = SESSION.get()
        fh.write(f"{port} {what}" + (f" session={session}" if session else "") + "\n")


class SshIO(fd.TelnetIO):
    """The same line editor as the Telnet one over an SSH channel (Enter is CR)."""

    def __init__(self, process: asyncssh.SSHServerProcess[str]) -> None:
        self.process = process
        self._after_cr = False

    def write(self, text: str) -> None:
        self.process.stdout.write(text)

    async def read_key(self) -> str:
        while True:
            ch = await self.process.stdin.read(1)
            if not ch:
                raise asyncio.IncompleteReadError(b"", 1)
            if ch == "\n" and self._after_cr:
                self._after_cr = False
                continue
            self._after_cr = ch == "\r"
            return "\n" if ch == "\r" else ch


class LoggedShell(fd.Shell):
    """The device's CLI, noting every line it receives so a test can prove what reached it."""

    port = 0

    async def handle(self, raw: str) -> bool:
        note(self.port, f"cmd {raw.strip()!r}")
        return await super().handle(raw)


async def serial_line(device: fd.Device, io: fd.TelnetIO, transport: str, port: int) -> None:
    """The device behind the line: silent until Enter, then its own login and CLI."""
    await io.read_line(echo=False)  # the wake-up Enter (anything typed before it is dropped)
    note(port, f"{transport} wake {device.hostname}")
    for _ in range(3):
        io.write("\r\nUsername:")
        user = await io.read_line(echo=True)
        io.write("Password:")
        password = await io.read_line(echo=False)
        good = user == device.user and password == device.password
        note(
            port, f"{transport} auth {'ok' if good else 'rejected'} {device.hostname}"
        )  # no secret
        if good:
            break
        io.write("Error: Local authentication is rejected\r\n")
    else:
        return
    note(port, f"{transport} login {device.hostname}")
    shell = LoggedShell(device, f"console-{transport}", io.write, io.read_key)
    shell.port = port
    io.write("\r\n" + shell.prompt())
    while True:
        line = await io.read_line(echo=True)
        if not await shell.handle(line):
            break
        io.write(shell.prompt())
    note(port, f"{transport} logout {device.hostname}")


class ConsoleSSH(asyncssh.SSHServer):
    def begin_auth(self, username: str) -> bool:
        return True

    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        return username == SERVER_USER and password == SERVER_PASSWORD


def ssh_handler(device: fd.Device, port: int):  # type: ignore[no-untyped-def]
    async def handle(process: asyncssh.SSHServerProcess[str]) -> None:
        new_session()
        process.channel.set_echo(False)
        process.channel.set_line_mode(False)
        with contextlib.suppress(asyncio.IncompleteReadError, ConnectionError, asyncssh.Error):
            await serial_line(device, SshIO(process), "ssh", port)
        process.exit(0)

    return handle


def telnet_handler(device: fd.Device, port: int):  # type: ignore[no-untyped-def]
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        new_session()
        try:
            await serial_line(device, fd.TelnetIO(reader, writer), "telnet", port)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            note(port, f"telnet closed {device.hostname}")

    return handle


def host_key() -> asyncssh.SSHKey:
    KEYS.mkdir(parents=True, exist_ok=True)
    path = KEYS / "console_ed25519"
    if not path.exists():
        asyncssh.generate_private_key("ssh-ed25519").write_private_key(str(path))
    return asyncssh.read_private_key(str(path))


async def main() -> int:
    devices = load_devices()
    lines = load_lines(devices)
    key = host_key()
    for port, method, device in lines:
        if method == "ssh":
            await asyncssh.create_server(
                ConsoleSSH, "", port, server_host_keys=[key],
                process_factory=ssh_handler(device, port), encoding="utf-8",
            )  # fmt: skip
        else:
            await asyncio.start_server(telnet_handler(device, port), "0.0.0.0", port)  # noqa: S104
    mgmt = load_mgmt()
    by_ip = {d.ip: d for d in mgmt}
    for d in mgmt:  # one secondary address per device, like zt-lab-cli
        subprocess.run(["ip", "addr", "add", f"{d.ip}/24", "dev", "eth0"], check=False)  # noqa: S603, S607, ASYNC221
        await asyncssh.create_server(
            lambda: fd.SSHServer(by_ip), d.ip, 22, server_host_keys=[key],
            process_factory=fd.ssh_session, encoding="utf-8",
        )  # fmt: skip
        await asyncio.start_server(lambda r, w: fd.telnet_session(by_ip, r, w), d.ip, 23)
    Path("/tmp/zt-lab-console.ready").write_text("ok")  # noqa: S108, ASYNC240
    print(f"zt-lab-console: {len(lines)} lines ready", flush=True)
    await asyncio.Event().wait()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
