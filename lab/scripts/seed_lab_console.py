#!/usr/bin/env python3
# ruff: noqa: E501, S101
"""Prepare the DEV database to try the SAFE console (ADR-094) against ``zt-lab-console``. LAB ONLY.

    uv run python lab/scripts/seed_lab_console.py

Idempotent, by name. Creates the console servers (SSH and Telnet) and three nodes whose management IP
(172.31.10.104-106) nobody answers, each with a line of the simulated console server:

* ``C1-24-XXX``  Huawei,   line 7001 (SSH)     -> the right device
* ``C2-07-YYY``  Cisco XE, line 7002 (Telnet)  -> the right device
* ``C3-99-ZZZ``  Huawei,   line 7003 (SSH)     -> the line is wired to ANOTHER device (identity refusal)

Stage 1 (ADR-095, automatic diagnosis of an alarm) re-points ``C1-24-XXX`` to line 2001 and adds, each already
silent so its alarm opens by itself and the worker diagnoses it:

* ``D1-PING-SSH``     172.31.10.121: SSH answers on the management IP, ping and SNMP do not (line 2002 exists)
* ``D3-OTRO-EQUIPO``  line 2004, wired to another device
* ``D4-SIN-VIAS``     nothing answers and it has no console line

Their profile and sysName are set as if a past discovery had identified them (the management network
has been down since). The SSH host keys of the lines are accepted the lab's way: read from the container
we run (a trustworthy route in the lab). The passwords below are LAB FIXTURES (lab/cli-sim/*.conf)."""

import asyncio

import asyncssh
from sqlalchemy import select

from ztnms.core import cli_credentials as pool
from ztnms.core import console as console_inv
from ztnms.core import inventory as inv
from ztnms.core import ssh_hostkeys as hk
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CliCredential, ConsoleServer, Node, Site, SnmpCredential
from ztnms.modules.cli.access import encrypt_secret

CONSOLE_HOST = "172.31.10.120"
SERVER_CRED = ("lab-consola-servidor", "ztconsole", "zt-lab-console-pass")
DEVICE_CRED = ("lab-consola-equipo", "ztlab", "zt-lab-cli-pass")
SNMP_CRED = ("lab-consola-snmp", "zt-console-lab")
DIAG = (
    # name, management ip, profile, line (None: no console), CLI method on the management IP
    ("D1-PING-SSH", "172.31.10.121", "huawei-vrp", 2002, "ssh"),
    ("D3-OTRO-EQUIPO", "172.31.10.109", "huawei-vrp", 2004, "none"),
    ("D4-SIN-VIAS", "172.31.10.108", "huawei-vrp", None, "none"),
)
NODES = (
    # name, management ip (answers nothing), profile, vendor, server method, line
    ("C1-24-XXX", "172.31.10.104", "huawei-vrp", "Huawei", "ssh", 7001),
    ("C2-07-YYY", "172.31.10.105", "cisco-iosxe", "Cisco", "telnet", 7002),
    ("C3-99-ZZZ", "172.31.10.106", "huawei-vrp", "Huawei", "ssh", 7003),
)


async def trust_line(db, node, port, host=CONSOLE_HOST):  # type: ignore[no-untyped-def]
    key = await asyncssh.get_server_host_key(host, port)
    assert key is not None
    await hk.trust(
        db, node, port, key.get_fingerprint("sha256"), user_id=None, source="lab",
        key_type=key.algorithm.decode(), note="laboratorio",
    )  # fmt: skip


async def seed() -> None:
    settings = Settings()
    engine = create_engine(settings, pool_size=1)
    box = SecretBox(settings.secret_key)
    try:
        async with create_session_factory(engine)() as db:

            async def cli_cred(spec: tuple[str, str, str]) -> CliCredential:
                found = (
                    await db.execute(select(CliCredential).where(CliCredential.name == spec[0]))
                ).scalar_one_or_none()
                if found is None:
                    found = CliCredential(
                        name=spec[0],
                        username=spec[1],
                        secret_enc=encrypt_secret(box, spec[2], None),
                    )
                    db.add(found)
                    await db.flush()
                return found

            server_cred, device_cred = await cli_cred(SERVER_CRED), await cli_cred(DEVICE_CRED)
            snmp = (
                await db.execute(select(SnmpCredential).where(SnmpCredential.name == SNMP_CRED[0]))
            ).scalar_one_or_none() or await inv.save_credential(
                db,
                box,
                credential=None,
                name=SNMP_CRED[0],
                version=inv.SnmpVersion.V2C,
                community=SNMP_CRED[1],
            )
            servers: dict[str, ConsoleServer] = {}
            for method in ("ssh", "telnet"):
                name = f"lab-consola-{method}"
                servers[method] = (
                    await db.execute(select(ConsoleServer).where(ConsoleServer.name == name))
                ).scalar_one_or_none() or await console_inv.save_server(
                    db,
                    server=None,
                    name=name,
                    host=CONSOLE_HOST,
                    method=method,
                    credential_id=server_cred.id if method == "ssh" else None,
                    note="zt-lab-console (laboratorio)",
                )
            site = (
                await db.execute(select(Site).where(Site.name == "LAB Consolas"))
            ).scalar_one_or_none()
            site = site or await inv.save_site(db, site=None, name="LAB Consolas")
            for name, ip, profile, vendor, method, line in NODES:
                node = (
                    await db.execute(select(Node).where(Node.mgmt_ip == ip))
                ).scalar_one_or_none()
                if node is None:
                    node = await inv.create_node(
                        db,
                        mgmt_ip=ip,
                        site_id=site.id,
                        role=inv.NodeRole.PE,
                        snmp_credential_id=snmp.id,
                        display_name=name,
                    )
                node.sys_name, node.profile_id, node.vendor = name, profile, vendor
                await pool.set_chain(db, "node", node.id, [device_cred.id])
                await console_inv.assign(db, node, servers[method].id, line, device_cred.id)
                if method == "ssh":
                    key = await asyncssh.get_server_host_key(CONSOLE_HOST, line)
                    assert key is not None
                    await hk.trust(
                        db,
                        node,
                        line,
                        key.get_fingerprint("sha256"),
                        user_id=None,
                        source="lab",
                        key_type=key.algorithm.decode(),
                        note="zt-lab-console (laboratorio)",
                    )
            # --- stage 1: C1-24-XXX on line 2001, plus three silent nodes -------------------------
            first = (
                await db.execute(select(Node).where(Node.mgmt_ip == "172.31.10.104"))
            ).scalar_one()
            await console_inv.assign(db, first, servers["ssh"].id, 2001, device_cred.id)
            await trust_line(db, first, 2001)
            silent = [first]
            for name, ip, profile, line, method in DIAG:
                node = (
                    await db.execute(select(Node).where(Node.mgmt_ip == ip))
                ).scalar_one_or_none()
                if node is None:
                    node = await inv.create_node(
                        db,
                        mgmt_ip=ip,
                        site_id=site.id,
                        role=inv.NodeRole.PE,
                        snmp_credential_id=snmp.id,
                        display_name=name,
                        cli_method=inv.CliMethod(method),
                    )
                node.sys_name, node.profile_id, node.vendor = name, profile, "Huawei"
                await pool.set_chain(db, "node", node.id, [device_cred.id])
                if line is not None:
                    await console_inv.assign(db, node, servers["ssh"].id, line, device_cred.id)
                    await trust_line(db, node, line)
                if method == "ssh":
                    await trust_line(db, node, 22, host=ip)
                silent.append(node)
            for node in silent:  # already silent: the evaluator opens the alarm at its next pass
                node.mon_status, node.mon_fail_count = "warning", 3
                node.mon_detail = "SNMP sin respuesta en consultas consecutivas"
            await db.commit()
    finally:
        await engine.dispose()
    print(
        "SAFE console lab ready: servers lab-consola-ssh/-telnet, nodes",
        ", ".join(n[0] for n in NODES),
    )


if __name__ == "__main__":
    asyncio.run(seed())
