"""Seeds / removes the events of the browser check (nodes 198.18.241.x, site TXV01) and an admin.
usage: events_seed.py setup | teardown   (setup prints "user password")"""

import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func

from tests.integration.webtools import PASSWORD, cleanup, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Event, Node, Site
from ztnms.core.roles import UserRole

settings = Settings()
TAG = "zt-evb"


async def wipe() -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(Event).where(Event.message.like(f"{TAG}%")))
            await db.execute(delete(Node).where(func.host(Node.mgmt_ip).like("198.18.241.%")))
            await db.execute(delete(Site).where(Site.nemonico == "TXV01"))
            await db.commit()
    finally:
        await engine.dispose()


async def seed() -> None:
    await wipe()
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="browser events", nemonico="TXV01")
            db.add(site)
            await db.flush()
            live = Node(mgmt_ip="198.18.241.1", role="otro", site_id=site.id, sys_name="<private>")
            gone = Node(
                mgmt_ip="198.18.241.2", role="otro", site_id=site.id, sys_name="nodo-borrado"
            )
            db.add_all([live, gone])
            await db.flush()
            now = datetime.now(UTC)
            ref = {
                "id": live.id,
                "ip": "198.18.241.1",
                "name": None,
                "site": "TXV01",
                "vendor": "Huawei",
                "model": "NE8000",
            }
            gref = {"id": gone.id, "ip": "198.18.241.2", "name": "nodo-borrado", "site": "TXV01"}
            for i in range(60):  # older noise: two pages of the full list
                db.add(
                    Event(
                        kind="lldp",
                        node_id=live.id,
                        message=f"{TAG} lldp {i:02d}",
                        at=now - timedelta(days=3, minutes=i),
                        data={},
                    )
                )
            db.add(
                Event(
                    kind="status",
                    node_id=gone.id,
                    severity="warn",
                    message=f"{TAG} nodo-borrado: UP → DOWN (sin respuesta)",
                    at=now - timedelta(minutes=9),
                    data={"node": gref, "from": "up", "to": "down", "reason": "sin respuesta SNMP"},
                )
            )
            db.add(
                Event(
                    kind="discovery",
                    node_id=live.id,
                    severity="warn",
                    message=f"{TAG} Discovery de 198.18.241.1: 71 componentes",
                    at=now - timedelta(minutes=3),
                    data={
                        "node": ref,
                        "result": "partial",
                        "components": 71,
                        "pdus": 900,
                        "counts": {"base": 12, "interfaces": 54},
                        "tables": {"ifTable": "found", "bgp": "error: timeout"},
                        "errors": {"bgp": "error: timeout"},
                        "stages": [
                            {"stage": "identify", "status": "ok", "reason": ""},
                            {"stage": "lldp", "status": "pending", "reason": ""},
                        ],
                    },
                )
            )
            db.add(
                Event(
                    kind="node_added",
                    node_id=live.id,
                    message=f"{TAG} Nodo 198.18.241.1 agregado",
                    at=now - timedelta(minutes=2),
                    data={"node": ref, "role": "otro"},
                )
            )
            db.add(
                Event(
                    kind="status",
                    node_id=live.id,
                    severity="error",
                    message=f"{TAG} 198.18.241.1: UP → DOWN (sin respuesta)",
                    at=now - timedelta(minutes=1),
                    data={"node": ref, "from": "up", "to": "down", "reason": "sin respuesta SNMP"},
                )
            )
            db.add(
                Event(
                    kind="discovery",
                    node_id=live.id,
                    message=f"{TAG} Discovery antiguo de 198.18.241.1",
                    at=now - timedelta(seconds=30),
                    data={},
                )
            )
            await db.commit()
            await db.delete(gone)  # the node is deleted: its events keep what they recorded
            await db.commit()
    finally:
        await engine.dispose()


if sys.argv[1] == "setup":
    user = make_user(settings, UserRole.VIEWER, tag="evbrowser")
    run(seed())
    print(user, PASSWORD)
else:
    run(wipe())
    cleanup(settings)
