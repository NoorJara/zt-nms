# ruff: noqa: E501
"""After the browser run: the nodes are the SAME rows (ids), keep their monitoring and history, the
values are the expected ones, the conflict row kept the other operator's value, and discovery was
queued only for the batch whose operator explicitly requested it. usage: python -m tests.browser.update_check <ids.json>"""

import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import func, select

from ztnms.core import cli_credentials as pool
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    CatalogItem,
    CliCredential,
    Event,
    ImportJob,
    MonitoredItem,
    Node,
    NodeStage,
    Site,
)

ids = {k: int(v) for k, v in json.loads(Path(sys.argv[1]).read_text()).items()}
fails: list[str] = []


def check(cond: bool, what: str) -> None:
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


async def main() -> None:
    engine = create_engine(Settings(), pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            nodes = {
                n.id: n
                for n in (
                    await db.execute(select(Node).where(Node.id.in_(list(ids.values()))))
                ).scalars()
            }
            check(len(nodes) == 4, "the four nodes are still the same rows (same ids)")
            n1, n2, n3, n4 = (nodes[ids[f"198.18.243.{i}"]] for i in (1, 2, 3, 4))
            check(n1.display_name == "BROWSER-NUEVO-1", "node 1 was renamed (names file)")
            check(
                n4.display_name == "CSG-1-TXW02",
                "node 4: the empty cell of the names file kept its name (and its conflicting row in the combined file changed nothing)",
            )
            check(
                str(n2.mgmt_ip) == "198.18.243.102"
                and n2.display_name == "COMBI-2"
                and n2.role == "agregacion",
                "node 2 (combined): new IP, name and role, same row",
            )
            check(
                n2.cli_port == 2201,
                "node 2: CLI port from the parameter file; the combined file did not erase it",
            )
            chain = await pool.chain(db, "node", n2.id)
            cred = (
                (await db.execute(select(CliCredential.name).where(CliCredential.id.in_(chain))))
                .scalars()
                .all()
            )
            check(list(cred) == ["zt-browser-cli-a"], "node 2: CLI credential referenced by name")
            check(
                n3.role == "transporte",
                "node 3: the other operator's role stayed (conflict, not overwritten)",
            )
            check(
                n4.role == "P" and n4.cli_port == 2200,
                "node 4: role and CLI port from the parameter file",
            )
            check(
                str(n4.mgmt_ip) == "198.18.243.4",
                "node 4: the IP held by another node was not taken (conflict)",
            )
            site1 = await db.get(Site, n1.site_id)
            site2 = await db.get(Site, n4.site_id)
            check(
                site1 is not None and (site1.lat, site1.lon) == (-33.5, -70.7),
                "site TXW01: coordinates from the coordinates file (shared by its 3 nodes)",
            )
            check(
                site2 is not None and (site2.lat, site2.lon) == (-33.1, -70.1),
                "site TXW02: coordinates",
            )
            check(
                site1 is not None and site1.region == "Metropolitana",
                "site TXW01: region from the combined file",
            )
            mon = (
                await db.execute(
                    select(func.count())
                    .select_from(MonitoredItem)
                    .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .where(CatalogItem.node_id.in_(list(ids.values())))
                )
            ).scalar_one()
            check(
                mon == 4, "monitoring: the 4 monitored items are still attached to the same nodes"
            )
            for ip, nid in ids.items():
                cnt = (
                    await db.execute(
                        select(func.count())
                        .select_from(Event)
                        .where(Event.node_id == nid, Event.kind == "status")
                    )
                ).scalar_one()
                check(cnt == 1, f"history of {ip}: its original event is still on the node")
            upd = (
                await db.execute(
                    select(func.count())
                    .select_from(Event)
                    .where(Event.node_id.in_(list(ids.values())), Event.kind == "node_updated")
                )
            ).scalar_one()
            check(upd >= 4, f"each updated node got «Nodo actualizado» in its history ({upd})")
            stages = (
                await db.execute(
                    select(NodeStage.node_id, NodeStage.stage).where(
                        NodeStage.node_id.in_([n1.id, n2.id])
                    )
                )
            ).all()
            check(
                not any(nid == n2.id for nid, _ in stages), "the default IP change queued nothing"
            )
            check(
                (n1.id, "identify") in stages and (n1.id, "discover") in stages,
                "the explicit IP change queued identify and its discover dependent",
            )
            jobs = (await db.execute(select(func.count()).select_from(ImportJob))).scalar_one()
            check(
                jobs == int(Path(sys.argv[1]).with_name("jobs.txt").read_text()),
                "inventory only: no import job was created",
            )
    finally:
        await engine.dispose()


asyncio.run(main())
print("CHECK FAILED" if fails else "DB CHECK OK")
sys.exit(1 if fails else 0)
