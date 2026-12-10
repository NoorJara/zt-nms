#!/usr/bin/env python3
"""zt-nms — collect the output of a CLOSED list of read-only commands from a real node, for parser
regression tests (ADR-029). The CLI counterpart of collect_walk.sh.

Python 3 standard library only (runs on a server without internet). SSH uses the system OpenSSH
client driven through a pseudo-terminal; Telnet is spoken directly.

    tools/collect_cli.py --list                                   # commands per vendor and why
    tools/collect_cli.py --vendor huawei --host 10.0.0.1 --user ops --out pe1-cli
    tools/collect_cli.py --vendor cisco-iosxr --host 10.0.0.2 --user ops --transport telnet \\
                         --accept-cleartext-telnet --out p2-cli --only mpls_ldp_neighbor,bfd_session
    tools/collect_cli.py --vendor huawei --host 10.0.0.1 --user ops --out pe1-cli \\
                         --param ifname=GigabitEthernet0/1/0      # for commands with {ifname}

Safety:
- ONLY the commands listed in this file are ever sent (``display ...`` / ``show ...``), plus the
  vendor's "no paging" session command and ``quit``/``exit``. Every line goes through one guard
  that refuses anything else. There is no way to pass a free command.
- If the prompt ever looks like a configuration mode, the session is closed at once.
- One command at a time, with a timeout per command, a pause between commands and a size limit.
- SSH only to a host key you saved yourself after checking it (~/.zt-nms-collect_known_hosts);
  Telnet only with --accept-cleartext-telnet. This tool runs outside zt-nms: its sessions are not
  in the product's audit log.
- The password is read from ``ZTC_PASSWORD`` or asked without echo; it never appears on a command
  line (``ps``), in the output files or in the metadata.

Output directory: ``<key>.txt`` per command (raw output) and ``collect.meta`` (vendor, transport,
commands, timings, errors; no address, no user, no secrets). Next step (docs/LAB.md):

    python3 tools/anonymize_cli.py <out> --map mapping.json -o anon/<name>
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import os
import pty
import re
import select
import shutil
import socket
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "1.0"
MAX_OUTPUT = 5 * 1024 * 1024
PARAM_RE = {"ifname": re.compile(r"^[A-Za-z][A-Za-z0-9/.:_-]{1,63}$")}
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


@dataclass(frozen=True)
class Vendor:
    label: str
    prompt: re.Pattern[str]  # an exec prompt at the end of the buffer
    config_prompt: re.Pattern[str]  # a configuration-mode prompt: abort
    read_verb: str
    no_paging: tuple[str, ...]
    more: re.Pattern[str]
    quit: str
    commands: dict[str, tuple[str, str]] = field(default_factory=dict)  # key -> (command, why)


_CISCO_MORE = re.compile(r"\s*--\s?More\s?--\s*$")

VENDORS: dict[str, Vendor] = {
    "huawei": Vendor(
        label="Huawei VRP",
        prompt=re.compile(r"<[\w.\-/:]+>\s*$"),
        config_prompt=re.compile(r"\[[~*]?[\w.\-/:]+\]\s*$"),
        read_verb="display",
        no_paging=("screen-length 0 temporary",),
        more=re.compile(r"\s*-{2,}\s*More\s*-{2,}\s*$"),
        quit="quit",
        commands={
            "version": ("display version", "software version and model"),
            "device": ("display device", "boards and their status"),
            "interface_brief": ("display interface brief", "state and errors of every interface"),
            "lldp_neighbor_brief": ("display lldp neighbor brief", "LLDP neighbours (summary)"),
            "lldp_neighbor": ("display lldp neighbor", "LLDP neighbours (detail)"),
            "ospf_peer_brief": ("display ospf peer brief", "OSPF adjacencies"),
            "mpls_ldp_session": ("display mpls ldp session", "LDP sessions"),
            "mpls_ldp_peer": ("display mpls ldp peer", "LDP peers"),
            "mpls_l2vc": ("display mpls l2vc", "LDP pseudowires (detail)"),
            "mpls_l2vc_brief": ("display mpls l2vc brief", "LDP pseudowires (summary)"),
            "mpls_l2vpn_connection": ("display mpls l2vpn connection", "BGP L2VPN connections"),
            "bfd_session_all": ("display bfd session all", "BFD sessions"),
            "bgp_vpnv4_peer": ("display bgp vpnv4 all peer", "BGP VPNv4 peers"),
            "ip_vpn_instance": ("display ip vpn-instance", "VRFs"),
            "transceiver_verbose": ("display transceiver verbose", "optics with DDM"),
            "transceiver_interface": (
                "display transceiver interface {ifname} verbose",
                "optics of one interface (--param ifname=...)",
            ),
        },
    ),
    "cisco-iosxr": Vendor(
        label="Cisco IOS XR",
        prompt=re.compile(r"RP/\S+:[\w.\-]+#\s*$"),
        config_prompt=re.compile(r"\(config[^)]*\)#\s*$"),
        read_verb="show",
        no_paging=("terminal length 0",),
        more=_CISCO_MORE,
        quit="exit",
        commands={
            "version": ("show version", "software version and platform"),
            "interfaces_brief": ("show interfaces brief", "state of every interface"),
            "lldp_neighbors": ("show lldp neighbors", "LLDP neighbours"),
            "ospf_neighbor": ("show ospf neighbor", "OSPF adjacencies"),
            "mpls_ldp_neighbor": ("show mpls ldp neighbor", "LDP sessions (detail)"),
            "mpls_ldp_neighbor_brief": ("show mpls ldp neighbor brief", "LDP sessions (summary)"),
            "l2vpn_xconnect": ("show l2vpn xconnect", "pseudowires / cross-connects"),
            "bfd_session": ("show bfd session", "BFD sessions"),
            "bgp_vpnv4_summary": ("show bgp vpnv4 unicast summary", "BGP VPNv4 peers"),
            "vrf_all": ("show vrf all", "VRFs"),
        },
    ),
    "cisco-iosxe": Vendor(
        label="Cisco IOS XE / IOS",
        prompt=re.compile(r"(?m)^[\w.\-]+[>#]\s*$"),
        config_prompt=re.compile(r"\(config[^)]*\)#\s*$"),
        read_verb="show",
        no_paging=("terminal length 0",),
        more=_CISCO_MORE,
        quit="exit",
        commands={
            "version": ("show version", "software version and platform"),
            "ip_interface_brief": ("show ip interface brief", "state of every interface"),
            "lldp_neighbors": ("show lldp neighbors", "LLDP neighbours"),
            "ip_ospf_neighbor": ("show ip ospf neighbor", "OSPF adjacencies"),
            "mpls_ldp_neighbor": ("show mpls ldp neighbor", "LDP sessions"),
            "xconnect_all": ("show xconnect all", "pseudowires / cross-connects"),
            "mpls_l2transport_vc": ("show mpls l2transport vc", "pseudowires (AToM)"),
            "bfd_neighbors": ("show bfd neighbors", "BFD sessions"),
            "bgp_vpnv4_summary": ("show ip bgp vpnv4 all summary", "BGP VPNv4 peers"),
            "vrf": ("show vrf", "VRFs"),
            "interfaces_transceiver": ("show interfaces transceiver detail", "optics with DOM"),
        },
    ),
}
VENDORS["cisco-ios"] = VENDORS["cisco-iosxe"]


class RefusedError(Exception):
    """A line that the guard does not allow, or a configuration prompt."""


def build_command(vendor: Vendor, key: str, params: dict[str, str]) -> str:
    """The exact text for an allowed key, with validated parameters."""
    if key not in vendor.commands:
        raise RefusedError(f"command key {key!r} is not in the allowed list of {vendor.label}")
    text = vendor.commands[key][0]
    for name in re.findall(r"\{(\w+)\}", text):
        value = params.get(name)
        if value is None:
            raise RefusedError(f"{key} needs --param {name}=...")
        if name not in PARAM_RE or not PARAM_RE[name].match(value):
            raise RefusedError(f"invalid value for parameter {name!r}")
        text = text.replace("{" + name + "}", value)
    return text


def guard(vendor: Vendor, line: str, allowed: set[str]) -> str:
    """The single gate every line passes before it is sent to the device."""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in line):
        raise RefusedError("control characters are not allowed")
    if line in vendor.no_paging or line == vendor.quit:
        return line
    if line not in allowed or not line.startswith(vendor.read_verb + " ") or "|" in line:
        raise RefusedError(f"refused to send {line!r}: not an allowed read-only command")
    return line


# --- transports -----------------------------------------------------------------------------------


class Transport:
    def read(self, timeout: float) -> bytes:
        raise NotImplementedError

    def write(self, data: bytes) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


KNOWN_HOSTS = ".zt-nms-collect_known_hosts"  # in the home directory: public host keys only
# what the OpenSSH client prints when it refuses a changed host key
HOW_TO_TRUST = (
    "Read the key with «ssh-keyscan -p PORT HOST > key», compare «ssh-keygen -lf key» with what the"
    " device shows on its own console or in your inventory, and only then append that file. If a"
    " saved key changed and the device was not reinstalled, do not connect."
)
HOST_KEY_MARKS = ("REMOTE HOST IDENTIFICATION HAS CHANGED", "Host key verification failed")


def ssh_argv(
    ssh: str, host: str, port: int, user: str, known_hosts: Path, timeout: float
) -> list[str]:
    """``-F /dev/null``: nothing of the local ssh configuration (KnownHostsCommand, DNS records,
    proxies) takes part; the only trusted key is one saved in ``known_hosts``."""
    return [
        ssh, "-F", os.devnull, "-tt", "-p", str(port), "-l", user,
        "-o", f"UserKnownHostsFile={known_hosts}",
        "-o", "GlobalKnownHostsFile=/dev/null",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "VerifyHostKeyDNS=no",
        "-o", "UpdateHostKeys=no",
        "-o", "PreferredAuthentications=password,keyboard-interactive",
        "-o", "PubkeyAuthentication=no",
        "-o", "NumberOfPasswordPrompts=1",
        "-o", f"ConnectTimeout={int(timeout)}",
        "-o", "LogLevel=ERROR",
        "-e", "none",
        host,
    ]  # fmt: skip


class SshTransport(Transport):
    """System ``ssh`` under a pty (stdlib has no SSH). The password is typed at its prompt."""

    def __init__(self, host: str, port: int, user: str, known_hosts: Path, timeout: float) -> None:
        ssh = shutil.which("ssh")
        if ssh is None:
            raise SystemExit("the OpenSSH client (ssh) is not installed on this server")
        argv = ssh_argv(ssh, host, port, user, known_hosts, timeout)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:  # child
            os.execv(ssh, argv)  # noqa: S606 - fixed argv, no shell

    def read(self, timeout: float) -> bytes:
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return b""
        try:
            return os.read(self.fd, 65536)
        except OSError:
            raise EOFError from None

    def write(self, data: bytes) -> None:
        os.write(self.fd, data)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            os.close(self.fd)
        with contextlib.suppress(ChildProcessError):
            os.waitpid(self.pid, os.WNOHANG)


IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
T_ECHO, T_SGA = 1, 3


class TelnetTransport(Transport):
    """Minimal Telnet client: accepts server ECHO and SGA, refuses every other option."""

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.pending = b""

    def read(self, timeout: float) -> bytes:
        ready, _, _ = select.select([self.sock], [], [], timeout)
        if not ready:
            return b""
        chunk = self.sock.recv(65536)
        if not chunk:
            raise EOFError
        data = self.pending + chunk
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
                    reply = DO if opt in (T_ECHO, T_SGA) else DONT
                    self.sock.sendall(bytes([IAC, reply, opt]))
                elif cmd == DO:
                    self.sock.sendall(bytes([IAC, WONT, opt]))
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
        self.pending = data[i:]
        return bytes(out)

    def write(self, data: bytes) -> None:
        self.sock.sendall(data.replace(b"\xff", b"\xff\xff"))

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.sock.close()


# --- session --------------------------------------------------------------------------------------


class Session:
    def __init__(
        self, transport: Transport, vendor: Vendor, timeout: float, eol: bytes = b"\r"
    ) -> None:
        self.t = transport
        self.eol = eol  # a terminal sends CR over SSH; Telnet (NVT) sends CR LF
        self.vendor = vendor
        self.timeout = timeout
        self.allowed: set[str] = set()

    def read_until(self, patterns: list[re.Pattern[str]], timeout: float) -> tuple[int, str]:
        """Read until one pattern matches the end of the buffer. Answers paging prompts."""
        deadline = time.monotonic() + timeout
        buf = ""
        while time.monotonic() < deadline:
            try:
                chunk = self.t.read(min(1.0, max(0.05, deadline - time.monotonic())))
            except EOFError:
                if any(mark in buf for mark in HOST_KEY_MARKS):
                    raise ConnectionError(
                        "SSH host key not verified: the device's key is not the one saved in"
                        f" ~/{KNOWN_HOSTS}, or none is saved. No password was sent. {HOW_TO_TRUST}"
                    ) from None
                raise ConnectionError("the device closed the connection") from None
            if chunk:
                buf += ANSI.sub("", chunk.decode("utf-8", "replace")).replace("\r\n", "\n")
                buf = buf.replace("\r", "")
                if len(buf) > MAX_OUTPUT:
                    raise ConnectionError("output larger than the limit")
            if self.vendor.config_prompt.search(buf):
                raise RefusedError("the device shows a CONFIGURATION prompt: closing the session")
            if self.vendor.more.search(buf):
                buf = self.vendor.more.sub("", buf)
                self.t.write(b" ")  # next page (only happens if "no paging" was not accepted)
                continue
            for i, pat in enumerate(patterns):
                if pat.search(buf):
                    return i, buf
        raise TimeoutError(f"no answer within {timeout:.0f} s")

    def login(self, user: str, password: str, *, telnet: bool) -> None:
        user_re = re.compile(r"(?i)(user ?name|login)\s*:\s*$")
        pass_re = re.compile(r"(?i)password\s*:\s*$")
        fail_re = re.compile(r"(?i)(permission denied|authentication fail|rejected|invalid)[^\n]*$")
        sent_password = False
        for _ in range(4):
            which, _buf = self.read_until(
                [self.vendor.prompt, pass_re, user_re, fail_re], self.timeout
            )
            if which == 0:
                return
            if which == 3 or (which == 1 and sent_password):
                raise ConnectionError("authentication failed")
            if which == 2 and telnet:
                self.t.write(user.encode() + self.eol)
            elif which == 1:
                self.t.write(password.encode() + self.eol)  # the only place the password is used
                sent_password = True
        raise ConnectionError("could not log in")

    def run(self, line: str) -> str:
        """Send one guarded line and return its output (echo and final prompt removed)."""
        line = guard(self.vendor, line, self.allowed)
        self.t.write(line.encode() + self.eol)
        _, buf = self.read_until([self.vendor.prompt], self.timeout)
        body = self.vendor.prompt.sub("", buf)
        lines = body.split("\n")
        if lines and line in lines[0]:
            lines = lines[1:]
        return "\n".join(lines).strip("\n") + "\n"

    def close(self) -> None:
        with contextlib.suppress(OSError, RefusedError):
            self.t.write(guard(self.vendor, self.vendor.quit, self.allowed).encode() + self.eol)
        self.t.close()


def list_commands() -> int:
    for name, vendor in VENDORS.items():
        if name == "cisco-ios":
            continue
        print(f"{name} ({vendor.label}) — session: {', '.join(vendor.no_paging)}")
        for key, (command, why) in vendor.commands.items():
            print(f"  {key:26} {command:48} {why}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--list", action="store_true", help="show the allowed commands and exit")
    ap.add_argument("--vendor", choices=sorted(VENDORS))
    ap.add_argument("--host")
    ap.add_argument("--user")
    ap.add_argument("--transport", choices=["ssh", "telnet"], default="ssh")
    ap.add_argument("--port", type=int)
    ap.add_argument(
        "--accept-cleartext-telnet",
        action="store_true",
        help="Telnet cannot verify the device and sends the password in clear text",
    )
    ap.add_argument("--out", type=Path, help="output directory")
    ap.add_argument("--only", default="", help="comma-separated command keys (default: all)")
    ap.add_argument("--param", action="append", default=[], help="name=value for {name} commands")
    ap.add_argument("--timeout", type=float, default=30.0, help="seconds per command (default 30)")
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between commands (default 1)")
    args = ap.parse_args(argv)
    if args.list:
        return list_commands()
    if not (args.vendor and args.host and args.user and args.out):
        ap.error("--vendor, --host, --user and --out are required")
    vendor = VENDORS[args.vendor]
    params = dict(p.split("=", 1) for p in args.param if "=" in p)
    keys = [k for k in args.only.split(",") if k] or [
        k for k, (cmd, _) in vendor.commands.items() if "{" not in cmd or params
    ]
    try:
        plan = [(key, build_command(vendor, key, params)) for key in keys]
    except RefusedError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.transport == "telnet" and not args.accept_cleartext_telnet:
        print(
            "error: Telnet cannot verify the device and sends the password in clear text. Add"
            " --accept-cleartext-telnet if you decide to do it for this device.",
            file=sys.stderr,
        )
        return 2
    password = os.environ.get("ZTC_PASSWORD") or getpass.getpass("Password: ")
    args.out.mkdir(parents=True, exist_ok=True)
    port = args.port or (22 if args.transport == "ssh" else 23)
    meta: dict[str, object] = {
        "tool": f"collect_cli.py {VERSION}",
        "vendor": args.vendor,
        "transport": args.transport,
        "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "commands": [],
    }
    results: list[dict[str, object]] = []
    session: Session | None = None
    code = 0
    try:
        transport: Transport
        if args.transport == "ssh":
            known = Path.home() / KNOWN_HOSTS
            transport = SshTransport(args.host, port, args.user, known, args.timeout)
        else:
            transport = TelnetTransport(args.host, port, args.timeout)
        session = Session(
            transport, vendor, args.timeout, b"\r" if args.transport == "ssh" else b"\r\n"
        )
        session.allowed = {command for _, command in plan}
        session.login(args.user, password, telnet=args.transport == "telnet")
        for line in vendor.no_paging:
            session.run(line)
        for key, command in plan:
            started = time.monotonic()
            entry: dict[str, object] = {"key": key, "command": command}
            try:
                output = session.run(command)
                (args.out / f"{key}.txt").write_text(output, encoding="utf-8")
                entry.update(lines=output.count("\n"), seconds=round(time.monotonic() - started, 2))
                print(f"ok   {key:26} {output.count(chr(10)):5} lines", file=sys.stderr)
            except TimeoutError as exc:
                entry["error"] = str(exc)
                print(f"FAIL {key:26} {exc}", file=sys.stderr)
                code = 1
                results.append(entry)
                break  # the session state is unknown after a timeout
            results.append(entry)
            time.sleep(args.pause)
    except RefusedError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        meta["refused"] = str(exc)
        code = 3
    except (ConnectionError, TimeoutError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        meta["error"] = str(exc)
        code = 1
    finally:
        if session is not None:
            session.close()
        meta["commands"] = results
        meta["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        (args.out / "collect.meta").write_text(
            json.dumps(meta, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return code


if __name__ == "__main__":
    sys.exit(main())
