#!/usr/bin/env python3
# ruff: noqa: E501, S101, S603, S607, PT018, RUF002
"""zt-lab-topo CLI side — the SSH/Telnet devices of the interconnected lab. LAB ONLY.

Runs the personas of ``zt-lab-cli`` (``/usr/local/bin/zt-lab-cli``, imported as a module) with three
differences: every device has its OWN persistent SSH host key (``/keys``, written once, so fingerprints
survive restarts and can be verified once), a ``raisecom_ros`` persona exists, and the LLDP commands
are RENDERED from ``topology.json`` and the link state (``/state/links.json``) instead of read from a
file: a neighbour is shown by an end only when that end has LLDP and the link is up, with the
chassis id, port and management address of the peer. Everything else (version, etc.) is the static
output of the persona. Anything that is not a read command is refused and logged, as in zt-lab-cli.
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

CONF_DIR = Path(os.environ.get("TOPO_DIR", "/etc/zt-lab/topo"))
os.environ.setdefault("DEVICES_CONF", str(CONF_DIR / "devices.conf"))
KEYS = Path(os.environ.get("KEYS_DIR", "/keys"))
STATE = Path(os.environ.get("STATE_FILE", "/state/links.json"))

_loader = importlib.machinery.SourceFileLoader(
    "fake_device", "/usr/local/bin/zt-lab-cli"
)  # no .py suffix
_spec = importlib.util.spec_from_loader("fake_device", _loader)
assert _spec is not None and _spec.loader is not None
fd = importlib.util.module_from_spec(_spec)
sys.modules["fake_device"] = fd
_spec.loader.exec_module(fd)

import asyncssh  # noqa: E402  (after the module that needs it is loaded)

fd.PERSONAS["raisecom_ros"] = dataclasses.replace(fd.PERSONAS["cisco_iosxe"], name="raisecom_ros")

TOPOLOGY = json.loads((CONF_DIR / "topology.json").read_text(encoding="utf-8"))
NODES = {n["hostname"]: n for n in TOPOLOGY["nodes"]}
BY_ID = {n["id"]: n for n in TOPOLOGY["nodes"]}


def link_up(link_id: str) -> bool:
    try:
        return json.loads(STATE.read_text(encoding="utf-8")).get(link_id, "up") != "down"
    except (OSError, ValueError):
        return True


def neighbours(hostname: str) -> list[tuple[str, dict, str]]:
    """(local port, peer node, peer port) of every neighbour THIS device sees right now."""
    me = NODES[hostname]
    out = []
    for link in TOPOLOGY["links"]:
        if not link_up(link["id"]):
            continue
        for mine, peer in (("a", "b"), ("b", "a")):
            end, other = link[mine], link[peer]
            if end["node"] == me["id"] and end["lldp"]:
                out.append((end["port"], BY_ID[other["node"]], other["port"]))
    return sorted(out)


def _huawei_mac(mac: str) -> str:
    raw = mac.replace(":", "")
    return f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}"


def render_huawei(hostname: str) -> str:
    found = neighbours(hostname)
    if not found:
        return "No LLDP neighbors.\r\n"
    blocks = []
    for port, peer, peer_port in found:
        blocks.append(
            f"{port} has 1 neighbor(s):\n\n"
            "Neighbor index    :1\n"
            "Chassis type      :MAC address\n"
            f"Chassis ID        :{_huawei_mac(peer['mac'])}\n"
            "Port ID type      :Interface name\n"
            f"Port ID           :{peer_port}\n"
            f"Port description  :to {hostname} {port}\n"
            f"System name       :{peer['hostname']}\n"
            f"System description:Synthetic LLDP neighbour of zt-lab-topo ({peer['family']})\n"
            "System capabilities supported :bridge,router\n"
            "System capabilities enabled   :router\n"
            "Management address type       :ipv4\n"
            f"Management address            :{peer['ip']}\n"
            "Expired time      :105s\n"
        )
    return "\n".join(blocks)


def render_raisecom(hostname: str) -> str:
    found = neighbours(hostname)
    blocks = []
    for port, peer, peer_port in found:
        mac = peer["mac"].replace(":", "")
        blocks.append(
            f"Port: {port}\n"
            "Neighbor index: 1\n"
            "Chassis ID subtype: MAC address\n"
            f"Chassis ID: {mac[0:4]}.{mac[4:8]}.{mac[8:12]}\n"
            "Port ID subtype: Interface name\n"
            f"Port ID: {peer_port}\n"
            f"Port description: to {hostname} {port}\n"
            f"System name: {peer['hostname']}\n"
            f"Management address: {peer['ip']}\n"
            "TTL: 105\n"
        )
    return "\n".join(blocks)


RENDER = {
    ("huawei_vrp", "display lldp neighbor"): render_huawei,
    ("raisecom_ros", "show lldp remote detail"): render_raisecom,
}
_static = fd.output_for


def output_for(device, command):  # type: ignore[no-untyped-def]
    render = RENDER.get((device.persona.name, " ".join(command.lower().split())))
    if render is not None:
        return render(device.hostname)
    return _static(device, command)


fd.output_for = output_for


def host_key(device) -> asyncssh.SSHKey:  # type: ignore[no-untyped-def]
    """The device's own ed25519 key: made once, kept in /keys (a volume), fingerprint written next to it."""
    KEYS.mkdir(parents=True, exist_ok=True)
    path = KEYS / f"{device.hostname}.key"
    if path.exists():
        key = asyncssh.read_private_key(str(path))
    else:
        key = asyncssh.generate_private_key("ssh-ed25519")
        key.write_private_key(str(path))
        path.chmod(0o600)
    return key


def write_inventory(devices) -> None:  # type: ignore[no-untyped-def]
    """/keys/hostkeys.csv: ``ip_gestion,huella_sha256,puerto,tipo`` — the format of CLI › Identidad SSH."""
    lines = ["ip_gestion,huella_sha256,puerto,tipo"]
    for d in devices:
        key = host_key(d)
        lines.append(f"{d.ip},{key.get_fingerprint('sha256')},22,{key.algorithm.decode()}")
    (KEYS / "hostkeys.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


async def main() -> int:
    devices = fd.load_devices()
    by_ip = {d.ip: d for d in devices}
    for d in devices:
        subprocess.run(["ip", "addr", "add", f"{d.ip}/24", "dev", "eth0"], check=False)  # noqa: ASYNC221
    write_inventory(devices)
    for d in devices:
        await asyncssh.create_server(
            lambda: fd.SSHServer(by_ip), d.ip, 22, server_host_keys=[host_key(d)],
            process_factory=fd.ssh_session, encoding="utf-8",
        )  # fmt: skip
        await asyncio.start_server(lambda r, w: fd.telnet_session(by_ip, r, w), d.ip, 23)
    Path("/tmp/zt-lab-topo-cli.ready").write_text("ok")  # noqa: S108, ASYNC240
    print(f"zt-lab-topo: {len(devices)} CLI devices ready", flush=True)
    await asyncio.Event().wait()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
