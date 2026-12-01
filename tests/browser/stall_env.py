"""Inside the isolated api container of ``scripts/test_poller_stall.sh``: seed the node and its one
item, and report what is saved. ``python - <command> [args]`` prints one JSON line. SYNTHETIC lab
data; it refuses any database but the isolated one.
"""

import asyncio
import json
import sys
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text, update

from ztnms.core import auth, pipeline
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.selfhealth import health

DATABASE = "ztnms_iso_stall"
INTERVAL_S = 300


async def seed(db: Any, settings: Settings, node_ip: str, password: str) -> dict[str, Any]:
    await auth.create_user(db, "stall", password, UserRole.ADMIN, must_change_password=False)
    box = SecretBox(settings.secret_key)
    cred = await inv.save_credential(
        db, box, credential=None, name="lab-stall", version=inv.SnmpVersion.V2C,
        community="zt-huawei",
    )  # fmt: skip
    site = await inv.save_site(db, site=None, name="SINTETICO-stall")
    node = await inv.create_node(
        db, mgmt_ip=node_ip, site_id=site.id, role=inv.NodeRole.ACCESS, snmp_credential_id=cred.id
    )
    node.display_name = "SINTETICO-STALL-1"
    await pipeline.enqueue(db, node.id, load_modules(settings.module_names).pipeline_stages)
    await db.commit()
    return {"node": node.id}


async def only_uptime(db: Any) -> dict[str, Any]:
    """The one item of the demonstration, every 300 s; nothing else of the node is read."""
    item = await db.scalar(
        select(CatalogItem).where(CatalogItem.metric_key == "sys.uptime").limit(1)
    )
    if item is None:
        return {"item": None}
    await db.execute(
        update(MonitoredItem).where(MonitoredItem.origin != "internal").values(enabled=False)
    )
    mon = await db.scalar(select(MonitoredItem).where(MonitoredItem.catalog_item_id == item.id))
    if mon is None:
        mon = MonitoredItem(catalog_item_id=item.id, origin="manual", interval_s=INTERVAL_S)
        db.add(mon)
    mon.enabled, mon.interval_s = True, INTERVAL_S
    await db.commit()
    return {"item": item.id}


async def state(db: Any, settings: Settings) -> dict[str, Any]:
    report = await health.report(db, settings)
    rows = await db.execute(
        text(
            "SELECT s.time FROM sample s JOIN monitored_item m ON m.catalog_item_id = s.item_id "
            "WHERE m.origin <> 'internal' AND m.enabled ORDER BY s.time"
        )
    )
    alerts = await db.execute(
        text(
            "SELECT a.id, a.state, a.title, a.node_id, a.opened_at, a.resolved_at, "
            "a.detail->>'work_recovery' AS proof, (SELECT json_agg(json_build_object('kind', "
            "e.kind, 'message', e.message) ORDER BY e.time, e.id) FROM alert_event e "
            "WHERE e.alert_id = a.id) AS history FROM alert a ORDER BY a.id"
        )
    )
    node = await db.scalar(select(Node).where(Node.origin != "internal"))
    return {
        "now": datetime.now(UTC),
        "overall": report["status"],
        "poller": report["subsystems"]["poller"],
        "collection": report["collection"],
        "samples": [r.time for r in rows],
        "alerts": [dict(r._mapping) for r in alerts],
        "node_status": node.mon_status if node else None,
    }


async def main(command: str, *args: str) -> None:
    settings = Settings()
    if settings.db_name != DATABASE:
        raise SystemExit(f"refused: {settings.db_name} is not the isolated database")
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            if command == "seed":
                result = await seed(db, settings, *args)
            elif command == "item":
                result = await only_uptime(db)
            else:
                result = await state(db, settings)
    finally:
        await engine.dispose()
    print(json.dumps(result, default=str, ensure_ascii=False))


asyncio.run(main(*sys.argv[1:]))
