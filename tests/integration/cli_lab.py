"""Shared helpers: the three simulated CLI devices of zt-lab-cli as nodes of the test database."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import cli_credentials as pool
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.models import CliCredential, Node, Site
from ztnms.modules.cli import consent
from ztnms.modules.cli.access import encrypt_secret

LAB = Path(__file__).parents[2] / "lab" / "cli-sim"
SITE = "tc-cli"


@dataclass(frozen=True, slots=True)
class LabDevice:
    ip: str
    persona: str
    hostname: str
    user: str
    password: str
    profile: str


PROFILES = {"huawei_vrp": "huawei-vrp", "cisco_iosxr": "cisco-iosxr", "cisco_iosxe": "cisco-iosxe"}


def lab_devices() -> list[LabDevice]:
    out = []
    for line in (LAB / "devices.conf").read_text().splitlines():
        parts = line.split()
        if parts and not parts[0].startswith("#"):
            ip, persona, host, user, password = parts[:5]
            out.append(LabDevice(ip, persona, host, user, password, PROFILES[persona]))
    return out


async def clean(db: AsyncSession) -> None:
    sites = select(Site.id).where(Site.name.like(f"{SITE}%"))
    await db.execute(delete(Node).where(Node.site_id.in_(sites)))
    await db.execute(delete(Site).where(Site.name.like(f"{SITE}%")))
    await pool.purge_orphans(db)
    await db.execute(delete(CliCredential).where(CliCredential.name.like(f"{SITE}%")))
    await db.execute(text("DELETE FROM event WHERE kind LIKE 'tc_%'"))
    await db.commit()


async def lab_nodes(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    method: str = "ssh",
    site: str = SITE,
) -> dict[str, int]:
    """Create the three lab devices as nodes (hostname -> node id) with their CLI credential."""
    box = SecretBox(settings.secret_key)
    ids: dict[str, int] = {}
    async with fac() as db:
        site_row = await inv.save_site(db, site=None, name=site)
        for dev in lab_devices():
            cred = CliCredential(
                name=f"{SITE}-{dev.hostname}",
                username=dev.user,
                secret_enc=encrypt_secret(box, dev.password, None),
            )
            db.add(cred)
            await db.flush()
            node = await inv.create_node(
                db,
                mgmt_ip=dev.ip,
                site_id=site_row.id,
                role=inv.NodeRole.PE,
                snmp_credential_id=None,
                cli_method=inv.CliMethod(method),
            )
            await pool.set_chain(db, "node", node.id, [cred.id])
            node.sys_name = dev.hostname
            node.profile_id = dev.profile
            node.vendor = {"huawei-vrp": "Huawei"}.get(dev.profile, "Cisco")
            ids[dev.hostname] = node.id
            if method == "ssh":
                await trust_lab_key(db, node, dev.ip)
            else:
                await authorize(db, node)
        await db.commit()
    return ids


async def authorize(db: AsyncSession, node: Node) -> None:
    """The admin's authorization (ADR-111) for the routes the node uses now."""
    await db.flush()
    for kind in (consent.TELNET, consent.SAFE):
        seen = await consent.revision(db, node.id, kind)
        binding = await consent.current_binding(db, node, kind)
        if binding is not None:
            assert await consent.grant(db, node.id, kind, binding, None, "lab", seen=seen)


async def trust_lab_key(db: AsyncSession, node: Node, ip: str, port: int = 22) -> None:
    """The lab's way of «verifying by a trustworthy route»: the simulator's key is read straight
    from the container we just started. (The simulator makes a new key each time it starts.)"""
    import asyncssh

    from ztnms.core import ssh_hostkeys

    key = await asyncssh.get_server_host_key(ip, port)
    assert key is not None
    await ssh_hostkeys.trust(
        db, node, port, key.get_fingerprint("sha256"), user_id=None, source="lab",
        key_type=key.algorithm.decode(), note="zt-lab-cli (laboratorio)",
    )  # fmt: skip


def forbidden_log() -> str:
    """What zt-lab-cli refused (anything that is not a read command): must stay empty."""
    docker = shutil.which("docker") or "docker"
    cmd = [docker, "exec", "zt-lab-cli", "sh", "-c", "cat /var/log/zt-lab-cli/forbidden.log 2>&1"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
    out = proc.stdout.strip()
    return "" if out.startswith("cat:") else out
