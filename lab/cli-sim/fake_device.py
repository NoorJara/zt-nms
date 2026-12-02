#!/usr/bin/env python3
"""zt-lab-cli — simulated network devices with a CLI over SSH and Telnet. LAB ONLY.

Each line of /etc/zt-lab/devices.conf is one device::

    <ip> <persona> <hostname> <user> <password>

Personas: ``huawei_vrp`` (prompt ``<host>``, paging "---- More ----" until
``screen-length 0 temporary``), ``cisco_iosxr`` (``RP/0/RP0/CPU0:host#``) and ``cisco_iosxe``
(``host#``), both paging with " --More-- " until ``terminal length 0``.

Read-only commands answer with the text of ``/outputs/<persona>/<command with _ for spaces>.txt``
(synthetic outputs written for zt-nms). Anything that is not a read command is REFUSED and written
to /var/log/zt-lab-cli/forbidden.log, so tests can prove that zt-nms never sent it. Entering a
configuration mode is logged the same way and changes the prompt, like a real device would.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import subprocess
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import asyncssh

CONF = Path(os.environ.get("DEVICES_CONF", "/etc/zt-lab/devices.conf"))
OUTPUTS = Path(os.environ.get("OUTPUTS_DIR", "/outputs"))
LOG_DIR = Path(os.environ.get("LOG_DIR", "/var/log/zt-lab-cli"))
PAGE = 22
IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
ECHO, SGA = 1, 3


@dataclass(frozen=True)
class Persona:
    name: str
    prompt: str  # with {host}
    config_prompt: str
    read_verbs: tuple[str, ...]
    no_paging: tuple[str, ...]
    no_paging_reply: str
    more: str
    unknown: str
    config_commands: tuple[str, ...]
    quit_commands: tuple[str, ...]


PERSONAS = {
    "huawei_vrp": Persona(
        "huawei_vrp", "<{host}>", "[~{host}]", ("display",), ("screen-length 0 temporary",),
        "Info: The configuration takes effect on the current user terminal interface only.",
        "  ---- More ----", "Error: Unrecognized command found at '^' position.",
        ("system-view", "sys"), ("quit", "q"),
    ),
    "cisco_iosxr": Persona(
        "cisco_iosxr", "RP/0/RP0/CPU0:{host}#", "RP/0/RP0/CPU0:{host}(config)#", ("show",),
        ("terminal length 0",), "", " --More-- ", "% Invalid input detected at '^' marker.",
        ("configure", "configure terminal", "conf t", "config"), ("exit", "logout"),
    ),
    "cisco_iosxe": Persona(
        "cisco_iosxe", "{host}#", "{host}(config)#", ("show",), ("terminal length 0",), "",
        " --More-- ", "% Invalid input detected at '^' marker.",
        ("configure terminal", "conf t", "configure"), ("exit", "logout"),
    ),
}  # fmt: skip


@dataclass(frozen=True)
class Device:
    ip: str
    persona: Persona
    hostname: str
    user: str
    password: str


def load_devices() -> list[Device]:
    devices = []
    for line in CONF.read_text().splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        ip, persona, hostname, user, password = parts[:5]
        devices.append(Device(ip, PERSONAS[persona], hostname, user, password))
    return devices


def forbidden(device: Device, transport: str, command: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with (LOG_DIR / "forbidden.log").open("a", encoding="utf-8") as fh:
        fh.write(f"{device.ip} {transport} {command!r}\n")


def output_for(device: Device, command: str) -> str | None:
    name = re.sub(r"[^a-z0-9]+", "_", command.lower()).strip("_")
    path = OUTPUTS / device.persona.name / f"{name}.txt"
    if not path.is_file():
        return None
    return (
        path.read_text(encoding="utf-8")
        .replace("{host}", device.hostname)
        .replace("{ip}", device.ip)
    )


Write = Callable[[str], None]
ReadKey = Callable[[], Awaitable[str]]


class Shell:
    """One CLI session, shared by the SSH and Telnet front ends."""

    def __init__(self, device: Device, transport: str, write: Write, read_key: ReadKey) -> None:
        self.device = device
        self.transport = transport
        self.write = write
        self.read_key = read_key
        self.paging = True
        self.config = False

    def prompt(self) -> str:
        p = self.device.persona
        return (p.config_prompt if self.config else p.prompt).format(host=self.device.hostname)

    async def page(self, text: str) -> None:
        lines = text.rstrip("\n").split("\n")
        for shown, line in enumerate(lines, 1):
            self.write(line + "\r\n")
            if self.paging and shown % PAGE == 0 and shown < len(lines):
                self.write(self.device.persona.more)
                key = await self.read_key()
                self.write("\r" + " " * len(self.device.persona.more) + "\r")
                if key.lower() in ("q", "\x03"):
                    return

    async def handle(self, raw: str) -> bool:
        """Run one command line. Returns False to close the session."""
        p = self.device.persona
        command = " ".join(raw.split())
        if not command:
            return True
        low = command.lower()
        if self.config:
            forbidden(self.device, self.transport, command)
            if low in ("quit", "exit", "end", "return", "abort", "q"):
                self.config = False
            return True
        if low in p.quit_commands:
            return False
        if low in p.no_paging:
            self.paging = False
            if p.no_paging_reply:
                self.write(p.no_paging_reply + "\r\n")
            return True
        if low in p.config_commands:
            forbidden(self.device, self.transport, command)
            self.config = True
            return True
        if low.split()[0] in p.read_verbs:
            text = output_for(self.device, low)
            if text is not None:
                await self.page(text)
                return True
            self.write(" " * (len(self.prompt()) + len(command)) + "^\r\n" + p.unknown + "\r\n")
            return True
        forbidden(self.device, self.transport, command)
        self.write(" " * len(self.prompt()) + "^\r\n" + p.unknown + "\r\n")
        return True


# --- SSH ----------------------------------------------------------------------------------------


class SSHServer(asyncssh.SSHServer):
    def __init__(self, by_ip: dict[str, Device]) -> None:
        self.by_ip = by_ip
        self.device: Device | None = None

    def connection_made(self, conn: asyncssh.SSHServerConnection) -> None:
        local = conn.get_extra_info("sockname")[0]
        self.device = self.by_ip.get(local)
        conn.set_extra_info(zt_device=self.device)

    def begin_auth(self, username: str) -> bool:
        return True

    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        d = self.device
        return d is not None and username == d.user and password == d.password


async def ssh_session(process: asyncssh.SSHServerProcess[str]) -> None:
    device: Device | None = process.get_extra_info("zt_device")
    if device is None:
        process.exit(1)
        return
    process.channel.set_echo(False)
    process.channel.set_line_mode(False)

    async def read_key() -> str:
        return await process.stdin.read(1)

    shell = Shell(device, "ssh", process.stdout.write, read_key)
    with contextlib.suppress(asyncssh.BreakReceived, asyncssh.TerminalSizeChanged, ConnectionError):
        process.stdout.write("\r\n" + shell.prompt())
        buf = ""
        prev = ""
        while True:
            ch = await process.stdin.read(1)
            last, prev = prev, ch
            if not ch:
                break
            if ch == "\n" and last == "\r":
                continue  # CR LF is one Enter
            if ch in ("\r", "\n"):
                process.stdout.write("\r\n")
                line, buf = buf, ""
                if not await shell.handle(line):
                    break
                process.stdout.write(shell.prompt())
            elif ch in ("\x7f", "\x08"):
                if buf:
                    buf = buf[:-1]
                    process.stdout.write("\b \b")
            elif ch == "\x03":
                buf = ""
                process.stdout.write("\r\n" + shell.prompt())
            elif ch.isprintable():
                buf += ch
                process.stdout.write(ch)
    process.exit(0)


# --- Telnet -------------------------------------------------------------------------------------


class TelnetIO:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader = reader
        self.writer = writer

    def write(self, text: str) -> None:
        self.writer.write(text.encode("utf-8", "replace").replace(b"\xff", b"\xff\xff"))

    async def read_key(self) -> str:
        """One data byte, with telnet negotiation stripped (every option request is refused)."""
        while True:
            b = await self.reader.readexactly(1)
            if b[0] != IAC:
                return b.decode("latin-1")
            cmd = (await self.reader.readexactly(1))[0]
            if cmd in (DO, DONT, WILL, WONT):
                await self.reader.readexactly(1)
            elif cmd == SB:
                while True:
                    if (await self.reader.readexactly(1))[0] == IAC and (
                        await self.reader.readexactly(1)
                    )[0] == SE:
                        break
            elif cmd == IAC:
                return "\xff"

    async def read_line(self, *, echo: bool) -> str:
        buf = ""
        while True:
            ch = await self.read_key()
            if ch == "\r":
                continue
            if ch in ("\n", "\x00"):
                if ch == "\x00":
                    continue
                self.write("\r\n")
                return buf
            if ch in ("\x7f", "\x08"):
                if buf:
                    buf = buf[:-1]
                    if echo:
                        self.write("\b \b")
            elif ch.isprintable():
                buf += ch
                if echo:
                    self.write(ch)


async def telnet_session(
    by_ip: dict[str, Device], reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    device = by_ip.get(writer.get_extra_info("sockname")[0])
    io = TelnetIO(reader, writer)
    try:
        if device is None:
            return
        writer.write(bytes([IAC, WILL, ECHO, IAC, WILL, SGA]))  # the server echoes, char mode
        for _ in range(3):
            io.write("\r\nUsername:")
            await writer.drain()
            user = await io.read_line(echo=True)
            io.write("Password:")
            await writer.drain()
            password = await io.read_line(echo=False)
            if user == device.user and password == device.password:
                break
            io.write("Error: Local authentication is rejected\r\n")
        else:
            return
        shell = Shell(device, "telnet", io.write, io.read_key)
        io.write("\r\n" + shell.prompt())
        await writer.drain()
        while True:
            line = await io.read_line(echo=True)
            if not await shell.handle(line):
                break
            io.write(shell.prompt())
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        writer.close()


async def main() -> int:
    devices = load_devices()
    by_ip = {d.ip: d for d in devices}
    for d in devices:  # one secondary address per device, like zt-lab-snmpsim
        subprocess.run(["ip", "addr", "add", f"{d.ip}/24", "dev", "eth0"], check=False)  # noqa: S603, S607, ASYNC221
    key = asyncssh.generate_private_key("ssh-ed25519")
    for d in devices:
        await asyncssh.create_server(
            lambda: SSHServer(by_ip),
            d.ip,
            22,
            server_host_keys=[key],
            process_factory=ssh_session,
            encoding="utf-8",
        )
        await asyncio.start_server(lambda r, w: telnet_session(by_ip, r, w), d.ip, 23)
    Path("/tmp/zt-lab-cli.ready").write_text("ok")  # noqa: S108, ASYNC240 - container-local marker
    print(f"zt-lab-cli: {len(devices)} devices ready", flush=True)
    await asyncio.Event().wait()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
