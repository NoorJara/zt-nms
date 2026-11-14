"""Seed the DEV database with the lab SNMP credentials and bind them to the lab nodes (lab only).

    uv run python lab/scripts/seed_lab.py [--add-nodes]

* creates (idempotent, by name) one v2c credential per vendor family of the simulated lab: the same
  communities as ``lab/snmpsim/nodes.conf``;
* assigns each credential to the lab nodes already in the database (matched by management IP);
* with ``--add-nodes`` it also creates the missing lab nodes (site ``lab-snmpsim``) and queues the
  onboarding pipeline for them;
* ``--only IP[,IP]`` limits ``--add-nodes`` to those lab IPs; ``--rediscover`` queues the pipeline
  again for the lab nodes already present (e.g. after changing a recording);
* ``--links`` adds LLDP rows between the SNMP lab nodes .11 (NE8000) and .22 (ATN) so the validator
  has links with optical power on both ends (no CLI exists for these nodes; lab fixtures);
* removes the old per-node ``v2c-172.31.10.*`` credentials once nothing uses them.

Only IPs of the simulated lab (172.31.10.0/24) are touched. These communities are lab fixtures,
not secrets.
It is a lab tool: it is never part of the product bundle or of a migration.
"""

import argparse
import asyncio
import ipaddress

from sqlalchemy import delete, select

from ztnms.core import inventory as inv
from ztnms.core import pipeline
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import LldpNeighbor, Node, Site, SnmpCredential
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
    "172.31.10.23": ("lab-ericsson", inv.NodeRole.OTHER),  # FICTITIOUS MINI-LINK (M11)
    "172.31.10.13": ("lab-generic", inv.NodeRole.OTHER),
}


# (node ip, local interface, remote ip, remote interface); both ends carry optics in the recordings
LINKS = [
    ("172.31.10.11", "GigabitEthernet0/8/0", "172.31.10.22", "GigabitEthernet0/2/0"),
    ("172.31.10.11", "GigabitEthernet0/8/1", "172.31.10.22", "GigabitEthernet0/2/1"),
    ("172.31.10.11", "GigabitEthernet0/8/7", "172.31.10.22", "GigabitEthernet0/2/2"),  # weak Rx
]


async def _links(db, nodes: dict[str, Node]) -> int:  # type: ignore[no-untyped-def]
    count = 0
    await db.execute(
        delete(LldpNeighbor).where(LldpNeighbor.raw["lab_fixture"].astext == "true")
    )  # re-create the fixtures from LINKS
    for a_ip, a_if, b_ip, b_if in LINKS:
        a, b = nodes.get(a_ip), nodes.get(b_ip)
        if a is None or b is None:
            continue
        for here, here_if, there, there_if in ((a, a_if, b, b_if), (b, b_if, a, a_if)):
            chassis = f"02:00:00:00:{there.id:02x}:00"
            found = (
                await db.execute(
                    select(LldpNeighbor).where(
                        LldpNeighbor.node_id == here.id,
                        LldpNeighbor.local_if == here_if,
                        LldpNeighbor.remote_chassis_id == chassis,
                        LldpNeighbor.remote_port_id == there_if,
                    )
                )
            ).scalar_one_or_none()
            if found is None:
                db.add(
                    LldpNeighbor(
                        node_id=here.id, local_if=here_if, remote_chassis_id=chassis,
                        remote_port_id=there_if, remote_if=there_if,
                        remote_sys_name=f"lab-node-{there.id}", remote_mgmt_ip=there.mgmt_ip,
                        remote_node_id=there.id, state="active", raw={"lab_fixture": True},
                    )
                )  # fmt: skip
                count += 1
    return count


async def main(add_nodes: bool, only: set[str] | None, rediscover: bool, links: bool) -> None:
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
            if node is None and add_nodes and (only is None or ip in only):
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
            elif node is not None:
                if node.snmp_credential_id != creds[cred_name].id:
                    node.snmp_credential_id = creds[cred_name].id
                    assigned += 1
                if rediscover:
                    await pipeline.enqueue(db, node.id, stages)
        await db.flush()
        n_links = 0
        if links:
            by_ip = {n.mgmt_ip: n for n in (await db.execute(select(Node))).scalars() if n.mgmt_ip}
            n_links = await _links(db, {str(ip): n for ip, n in by_ip.items()})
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
        f"created nodes: {created}, old credentials removed: {removed}, links added: {n_links}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--add-nodes", action="store_true", help="create the missing lab nodes")
    parser.add_argument("--only", help="comma-separated lab IPs for --add-nodes")
    parser.add_argument("--rediscover", action="store_true", help="queue the pipeline again")
    parser.add_argument("--links", action="store_true", help="add LLDP fixtures .11 <-> .22")
    a = parser.parse_args()
    only = {x.strip() for x in a.only.split(",")} if a.only else None
    asyncio.run(main(a.add_nodes, only, a.rediscover, a.links))
