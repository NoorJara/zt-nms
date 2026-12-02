# ruff: noqa: E501
"""Inside the KEPT isolated environment of the correlation walk: point C1-24-XXX's SAFE console to a
Telnet server (line 2001), saved on the node like the operator saves it. Synthetic; isolated DB only.
``python /t/corr_telnet_env.py point|observe``. ``observe`` renews the synthetic port-down sample of
zd-acc1, as a poller would on its next pass (this environment runs none)."""

import asyncio
import json
import sys
from datetime import UTC, datetime

from sqlalchemy import select

from ztnms.core import console as console_inv
from ztnms.core import series
from ztnms.core.audit import Actor, record
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, ConsoleServer, MonitoredItem, Node


async def main(command: str) -> dict[str, object]:
    settings = Settings()
    if settings.db_name != "ztnms_iso_corr":
        sys.exit(f"refusing to run on {settings.db_name!r}")
    engine = create_engine(settings, pool_size=1)
    async with create_session_factory(engine)() as db:
        node = (await db.execute(select(Node).where(Node.display_name == "C1-24-XXX"))).scalar_one()
        out: dict[str, object] = {"node": node.id, "cli_method_before": node.cli_method}
        if command == "point":
            server = (
                await db.execute(
                    select(ConsoleServer).where(ConsoleServer.name == "corr-consola-telnet")
                )
            ).scalar_one_or_none()
            if server is None:
                server = await console_inv.save_server(
                    db,
                    server=None,
                    name="corr-consola-telnet",
                    host="172.31.10.140",
                    method="telnet",
                    credential_id=None,
                )
            await console_inv.assign(db, node, server.id, 2001)
            await record(
                db,
                Actor(None, "ope.sintetico"),
                "node.console_line",
                object_type="node",
                object_id=node.id,
                summary="línea 2001 en corr-consola-telnet (sintético)",
            )
            out |= {
                "server": server.name,
                "host": server.host,
                "method": server.method,
                "port": node.console_port,
                "cli_method": node.cli_method,
            }
        else:
            owner = (
                await db.execute(select(Node).where(Node.display_name == "zd-acc1"))
            ).scalar_one()
            mon = (
                await db.execute(
                    select(MonitoredItem).join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .where(CatalogItem.node_id == owner.id, CatalogItem.instance == "GigabitEthernet0/9/1")
                )
            ).scalar_one()  # fmt: skip
            now = datetime.now(UTC)
            mon.last_text, mon.last_at, mon.last_polled_at = "down", now, now
            await series.write_status(db, now, [(mon.id, "down")])
            out |= {"observed_at": now.isoformat()}
        await db.commit()
    await engine.dispose()
    return out


print(json.dumps(asyncio.run(main(sys.argv[1])), ensure_ascii=False))
