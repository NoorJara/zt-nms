"""SYNTHETIC trap fixture for the review of trap rules (LAB ONLY, no network).

Runs where zt-nms runs and feeds the real receiver pipeline with datagrams it builds itself, so
nothing is sent to or read from any device. Everything it creates is labelled SINTETICO, uses
198.18.0.0/15 addresses and invented enterprise OIDs, and ``remove`` deletes it.

    python synthetic_fixture.py seed
    python synthetic_fixture.py send --count 2 [--node 1] [--vlan 100] [--mac 0011223344aa]
    python synthetic_fixture.py recover [--node 1] [--vlan 100] [--mac 0011223344aa]
    python synthetic_fixture.py remove

In the development stack:  docker exec -i zt-trapd python - send --count 1 < this_file
"""

from __future__ import annotations

import argparse
import asyncio
import secrets
import time

from pyasn1.codec.ber import encoder
from pysnmp.proto.api import v2c as pmod
from sqlalchemy import select, text

from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site, SnmpCredential
from ztnms.modules.alerting.trapd import Datagram, TrapPipeline

SITE = "SINTETICO-traps"
CREDENTIAL = "sintetico-trap"
BASE = "1.3.6.1.4.1.99999.7"  # invented: no vendor uses it here
TRAP, BACK = f"{BASE}.0.1", f"{BASE}.0.2"
VLAN, MAC, PORT = f"{BASE}.1", f"{BASE}.2", f"{BASE}.3"
NODES = {1: "198.18.99.1", 2: "198.18.99.2"}


def datagram(community: str, oid: str, vlan: int, mac: str, uptime: int) -> bytes:
    pdu = pmod.TrapPDU()
    pmod.apiTrapPDU.set_defaults(pdu)
    pmod.apiTrapPDU.set_varbinds(
        pdu,
        [
            ("1.3.6.1.2.1.1.3.0", pmod.TimeTicks(uptime)),
            ("1.3.6.1.6.3.1.1.4.1.0", pmod.ObjectIdentifier(oid)),
            (VLAN, pmod.Integer(vlan)),
            (MAC, pmod.OctetString(hexValue=mac)),
            (PORT, pmod.Integer(7)),
        ],
    )
    pmod.apiTrapPDU.set_request_id(pdu, secrets.randbelow(2**30) + 1)
    msg = pmod.Message()
    pmod.apiMessage.set_defaults(msg)
    pmod.apiMessage.set_community(msg, community)
    pmod.apiMessage.set_pdu(msg, pdu)
    return bytes(encoder.encode(msg))


async def main(args: argparse.Namespace) -> None:
    settings = Settings()
    engine = create_engine(settings, pool_size=2)
    factory = create_session_factory(engine)
    box = SecretBox(settings.secret_key)
    try:
        async with factory() as db:
            site = await db.scalar(select(Site).where(Site.name == SITE))
            credential = await db.scalar(
                select(SnmpCredential).where(SnmpCredential.name == CREDENTIAL)
            )
            if args.action == "seed":
                if site is None:
                    site = await inv.save_site(db, site=None, name=SITE)
                if credential is None:
                    await inv.save_credential(
                        db, box, credential=None, name=CREDENTIAL, version=inv.SnmpVersion.V2C,
                        community=secrets.token_urlsafe(18), use_for_traps=True,
                    )  # fmt: skip
                for number, ip in NODES.items():
                    if await db.scalar(select(Node.id).where(Node.mgmt_ip == ip)) is None:
                        node = await inv.create_node(
                            db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.PE,
                            snmp_credential_id=None,
                        )  # fmt: skip
                        node.display_name = f"SINTETICO-SW-{number}"
                await db.commit()
                print("fixture listo:", SITE)
                return
            if args.action == "remove":
                if site is not None:
                    for sql in (
                        "DELETE FROM alert WHERE node_id IN "
                        "(SELECT id FROM node WHERE site_id = :s)",
                        "DELETE FROM alert_event WHERE node_id IN "
                        "(SELECT id FROM node WHERE site_id = :s)",
                        "DELETE FROM node WHERE site_id = :s",
                        "DELETE FROM site WHERE id = :s",
                    ):
                        await db.execute(text(sql), {"s": site.id})
                if credential is not None:
                    await db.delete(credential)
                await db.commit()
                print("fixture eliminado (las reglas creadas en la web se conservan)")
                return
            if credential is None:
                raise SystemExit("ejecute primero: seed")
            community = inv.decrypt_profile(box, credential).community or ""
        pipeline = TrapPipeline(factory, settings)
        oid = BACK if args.action == "recover" else TRAP
        count = 1 if args.action == "recover" else args.count
        for i in range(count):
            data = datagram(community, oid, args.vlan, args.mac, int(time.time() * 100) % 2**31 + i)
            await pipeline.process([Datagram(data, NODES[args.node], 40000, time.time())])
            await asyncio.sleep(0.05)
        # identical repeats the receiver grouped (no rule watched them) are written when due
        print(f"enviados {count} traps sintéticos ({oid}) como SINTETICO-SW-{args.node}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["seed", "send", "recover", "remove"])
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--node", type=int, choices=sorted(NODES), default=1)
    parser.add_argument("--vlan", type=int, default=100)
    parser.add_argument("--mac", default="0011223344aa")
    asyncio.run(main(parser.parse_args()))
