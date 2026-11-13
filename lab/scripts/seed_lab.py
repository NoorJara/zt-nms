"""Seed the DEV database with the lab SNMP credentials and bind them to the lab nodes (lab only).

    uv run python lab/scripts/seed_lab.py [--add-nodes]

* creates (idempotent, by name) one v2c credential per vendor family of the simulated lab: the same
  communities as ``lab/snmpsim/nodes.conf``;
* assigns each credential to the lab nodes already in the database (matched by management IP);
* with ``--add-nodes`` it also creates the missing lab nodes (site ``lab-snmpsim``) and queues the
  onboarding pipeline for them;
* removes the old per-node ``v2c-172.31.10.*`` credentials once nothing uses them.

Only IPs of the simulated lab (172.31.10.0/24) are touched. These communities are lab fixtures,
not secrets.
It is a lab tool: it is never part of the product bundle or of a migration.
"""

import argparse
import asyncio
import ipaddress

from sqlalchemy import select

from ztnms.core import inventory as inv
from ztnms.core import pipeline
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site, SnmpCredential
from ztnms.core.modules import load_modules

LAB_NET = ipaddress.ip_network("172.31.10.0/24")
# credential name -> community (shared per vendor family, see lab/snmpsim/nodes.conf)
CREDENTIALS = {
    "lab-huawei": "zt-huawei",
    "lab-huawei-sw": "zt-huawei-sw",
    "lab-cisco": "zt-cisco",
    "lab-raisecom": "zt-raisecom",
    "lab-ericsson": "zt-ericsson",
    "lab-generic": "zt-generic",
}
# ip -> (credential name, role); only used to create missing nodes with --add-nodes
NODES = {
    "172.31.10.11": ("lab-huawei", inv.NodeRole.PE),
    "172.31.10.17": ("lab-huawei", inv.NodeRole.PE),
    "172.31.10.18": ("lab-huawei", inv.NodeRole.ACCESS),
    "172.31.10.19": ("lab-huawei-sw", inv.NodeRole.OTHER),
    "172.31.10.20": ("lab-huawei", inv.NodeRole.OTHER),
    "172.31.10.22": ("lab-huawei", inv.NodeRole.ACCESS),
    "172.31.10.12": ("lab-cisco", inv.NodeRole.P),
    "172.31.10.14": ("lab-raisecom", inv.NodeRole.ACCESS),
    "172.31.10.15": ("lab-ericsson", inv.NodeRole.PE),
    "172.31.10.16": ("lab-ericsson", inv.NodeRole.OTHER),
    "172.31.10.13": ("lab-generic", inv.NodeRole.OTHER),
}


async def main(add_nodes: bool) -> None:
    if not all(ipaddress.ip_address(ip) in LAB_NET for ip in NODES):
        raise SystemExit("refusing: a node is outside the simulated lab network")
    settings = Settings()
    stages = load_modules(settings.module_names).pipeline_stages
    engine = create_engine(settings, pool_size=2)
    box = SecretBox(settings.secret_key)
    async with create_session_factory(engine)() as db:
        creds: dict[str, SnmpCredential] = {}
        for name, community in CREDENTIALS.items():
            existing = (
                await db.execute(select(SnmpCredential).where(SnmpCredential.name == name))
            ).scalar_one_or_none()
            creds[name] = await inv.save_credential(
                db, box, credential=existing, name=name, version=inv.SnmpVersion.V2C,
                community=community,
            )  # fmt: skip
        assigned = created = 0
        site_id: int | None = None
        for ip, (cred_name, role) in NODES.items():
            node = (await db.execute(select(Node).where(Node.mgmt_ip == ip))).scalar_one_or_none()
            if node is None and add_nodes:
                if site_id is None:
                    site = (
                        await db.execute(select(Site).where(Site.name == "lab-snmpsim"))
                    ).scalar_one_or_none() or await inv.save_site(
                        db, site=None, name="lab-snmpsim", region="laboratorio"
                    )
                    site_id = site.id
                node = await inv.create_node(
                    db, mgmt_ip=ip, site_id=site_id, role=role,
                    snmp_credential_id=creds[cred_name].id,
                )  # fmt: skip
                await pipeline.enqueue(db, node.id, stages)
                created += 1
            elif node is not None and node.snmp_credential_id != creds[cred_name].id:
                node.snmp_credential_id = creds[cred_name].id
                assigned += 1
        await db.flush()
        removed = 0
        old = await db.execute(
            select(SnmpCredential).where(SnmpCredential.name.like("v2c-172.31.10.%"))
        )
        for cred in old.scalars():
            usage = await inv.credential_usage(db, cred.id)
            if not any(usage.values()):
                await inv.delete_credential(db, cred)
                removed += 1
        await db.commit()
    await engine.dispose()
    print(
        f"credentials ok ({len(CREDENTIALS)}), reassigned nodes: {assigned}, "
        f"created nodes: {created}, old credentials removed: {removed}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--add-nodes", action="store_true", help="create the missing lab nodes")
    asyncio.run(main(parser.parse_args().add_nodes))
