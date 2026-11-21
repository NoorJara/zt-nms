"""Mixed-access fixtures drawn from the existing interconnected lab."""

import asyncio
from datetime import UTC, datetime

from sqlalchemy import select, update

from tests.integration.cli_lab import trust_lab_key
from ztnms.core import cli_credentials
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    CatalogItem,
    CliCredential,
    LldpNeighbor,
    Node,
    NodeComponent,
    SnmpCredential,
)
from ztnms.modules.cli.access import encrypt_secret
from ztnms.modules.topology.lldp import collect_node


async def setup() -> None:
    settings = Settings()
    assert settings.db_name.startswith("ztnms_noc_browser_")
    engine = create_engine(settings, pool_size=4)
    factory = create_session_factory(engine)
    try:
        async with factory() as db:
            site = await inv.save_site(db, site=None, name="Prueba de topología en vivo")
            profile = await db.scalar(
                select(SnmpCredential).where(SnmpCredential.name == "lab-huawei")
            )
            cli = await db.scalar(select(CliCredential).where(CliCredential.name == "lab-cli"))
            assert profile
            assert cli
            wrong = await inv.save_credential(
                db,
                SecretBox(settings.secret_key),
                credential=None,
                name="lab-snmp-incorrecta",
                version=inv.SnmpVersion.V2C,
                community="bench-incorrecta",
            )
            collect = {}
            for address, name, method, ports, credential_id in (
                (110, "PE-RAN-LAB1", inv.CliMethod.SSH, [(16, "0/8/0"), (17, "0/8/1")], profile.id),
                (111, "PE-RAN-LAB2", inv.CliMethod.TELNET, [(10, "0/3/4")], wrong.id),
                (
                    113,
                    "CSG-ATN-LAB-TXL03",
                    inv.CliMethod.TELNET,
                    [(3, "0/2/0"), (5, "0/2/2")],
                    profile.id,
                ),
                (114, "CSG-ACSR-LAB-TXL04", inv.CliMethod.TELNET, [(3, "0/2/0")], profile.id),
            ):
                ip = f"172.31.10.{address}"
                node = await inv.create_node(
                    db,
                    mgmt_ip=ip,
                    site_id=site.id,
                    role=inv.NodeRole.PE,
                    cli_method=method,
                    snmp_credential_id=credential_id,
                    display_name=name,
                )
                node.profile_id = "huawei-vrp"
                node.sys_name = name
                await cli_credentials.set_chain(db, "node", node.id, [cli.id])
                if address == 110:
                    await trust_lab_key(db, node, ip)
                collect[address] = node.id
                for index, port in ports:
                    comp = NodeComponent(
                        node_id=node.id,
                        kind="interface",
                        key=f"GigabitEthernet{port}",
                        snmp_index=str(index),
                        attrs={},
                    )
                    db.add(comp)
                    await db.flush()
                    db.add(
                        CatalogItem(
                            node_id=node.id,
                            component_id=comp.id,
                            category="interfaces",
                            metric_key="if.oper_status",
                            instance=str(index),
                            oid=f"1.3.6.1.2.1.2.2.1.8.{index}",
                            value_type="enum",
                            suggested_interval_s=300,
                            attrs={},
                        )
                    )
            await db.commit()
        for node_id in collect.values():
            await collect_node(factory, settings, node_id)
        async with factory() as db:
            pending = await db.get(Node, collect[111])
            assert pending is not None
            pending.cli_method = "ssh"
            rejected = CliCredential(
                name="lab-cli-incorrecta",
                username="ztlab",
                secret_enc=encrypt_secret(SecretBox(settings.secret_key), "incorrecta", None),
            )
            db.add(rejected)
            await db.flush()
            await cli_credentials.set_chain(db, "node", collect[114], [rejected.id])
            await db.execute(
                update(LldpNeighbor).values(last_seen_at=datetime(2020, 1, 1, tzinfo=UTC))
            )
            await db.commit()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(setup())
