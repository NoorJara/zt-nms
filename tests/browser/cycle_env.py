"""Inside the isolated copy of the alarm-cycle walk (``scripts/test_alarm_cycle.sh``): seed it
and report what it saved. Runs as ``python - <command> [args]`` in its api container and prints one
JSON line. SYNTHETIC lab data; it refuses any database but the isolated one.
"""

import asyncio
import json
import sys
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text

from ztnms.core import auth, pipeline
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Alert, AlertRule, CatalogItem, MonitoredItem, Node, NodeComponent
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.ai import brief, tools
from ztnms.modules.alerting import condition

DATABASE = "ztnms_iso_cycle"


async def seed(db: Any, settings: Settings, node_ip: str, password: str) -> dict[str, Any]:
    await auth.create_user(db, "ciclo", password, UserRole.ADMIN, must_change_password=False)
    box = SecretBox(settings.secret_key)
    cred = await inv.save_credential(
        db, box, credential=None, name="lab-ciclo", version=inv.SnmpVersion.V2C,
        community="zt-huawei", use_for_traps=True,
    )  # fmt: skip
    site = await inv.save_site(db, site=None, name="SINTETICO-ciclo")
    node = await inv.create_node(
        db, mgmt_ip=node_ip, site_id=site.id, role=inv.NodeRole.ACCESS, snmp_credential_id=cred.id
    )
    node.display_name = "SINTETICO-CICLO-1"
    await pipeline.enqueue(db, node.id, load_modules(settings.module_names).pipeline_stages)
    await db.commit()
    return {"node": node.id}


async def items(db: Any) -> dict[str, Any]:
    rows = await db.execute(
        select(CatalogItem, NodeComponent.key, NodeComponent.snmp_index)
        .join(NodeComponent, NodeComponent.id == CatalogItem.component_id)
        .where(CatalogItem.metric_key.in_(["optic.rx_power", "if.oper_status"]))
        .order_by(CatalogItem.metric_key, CatalogItem.id)
    )
    return {
        "items": [
            {"id": i.id, "metric": i.metric_key, "instance": i.instance, "oid": i.oid,
             "attrs": i.attrs, "component": key, "ifindex": index}
            for i, key, index in rows
        ]
    }  # fmt: skip


async def relax(db: Any, item_id: int) -> dict[str, Any]:
    """What an operator does to loosen the low RX limits of one item."""
    item = await db.get(CatalogItem, item_id)
    for severity, trigger, recover in (("warning", -26, -25), ("critical", -28, -27)):
        db.add(
            AlertRule(
                name=f"RX relajada ({severity})", metric_key=item.metric_key, scope_kind="item",
                scope_id=item_id, op="lt", trigger=trigger, recover=recover, severity=severity,
                for_s=300,
            )
        )  # fmt: skip
    await db.commit()
    return {"relaxed": item_id}


async def monitor(db: Any, item_id: int, enabled: bool, interval: int = 60) -> dict[str, Any]:
    mon = await db.scalar(select(MonitoredItem).where(MonitoredItem.catalog_item_id == item_id))
    if mon is None:
        mon = MonitoredItem(catalog_item_id=item_id, interval_s=interval, origin="manual")
        db.add(mon)
    mon.enabled, mon.interval_s = enabled, interval
    await db.commit()
    return {"item": item_id, "enabled": enabled}


async def state(db: Any, settings: Settings) -> dict[str, Any]:
    mods = frozenset(settings.module_names)
    ctx = tools.Ctx(
        db, UserRole.ADMIN,
        {"alerting.view": UserRole.VIEWER, "core.inventory.view": UserRole.VIEWER}, mods,
        settings=settings,
    )  # fmt: skip
    out = []
    for alert in (await db.scalars(select(Alert).order_by(Alert.id))).all():
        history = await db.execute(
            text(
                "SELECT time, kind, message, payload->'value' AS value FROM alert_event "
                "WHERE alert_id = :a ORDER BY time, id"
            ),
            {"a": alert.id},
        )
        said = await brief.of_alert(ctx, alert)
        judged = await condition.assess(db, alert, datetime.now(UTC))
        out.append(
            {
                "id": alert.id, "key": alert.dedup_key, "source": alert.source,
                "state": alert.state, "severity": alert.severity, "rule": alert.rule_key,
                "title": alert.title, "value": alert.value, "by": alert.resolved_by,
                "opened": alert.opened_at, "resolved": alert.resolved_at,
                "condition": judged.state if judged else None,
                "brief": {line.label: line.text for line in said.lines},
                "history": [dict(r._mapping) for r in history],
            }
        )  # fmt: skip
    readings = await db.execute(
        text(
            "SELECT c.id, c.metric_key, m.enabled, m.last_value, m.last_text, m.last_at, "
            "m.last_polled_at, m.last_error FROM monitored_item m "
            "JOIN catalog_item c ON c.id = m.catalog_item_id ORDER BY c.id"
        )
    )
    node = await db.scalar(select(Node).where(Node.origin != "internal"))
    return {
        "now": datetime.now(UTC),
        "alerts": out,
        "readings": [dict(r._mapping) for r in readings],
        "node": node
        and {
            "status": node.mon_status, "fails": node.mon_fail_count, "detail": node.mon_detail,
            "at": node.mon_status_at, "ok": node.mon_last_ok_at, "discovery": node.status,
        },
    }  # fmt: skip


async def main(command: str, *args: str) -> None:
    settings = Settings()
    if settings.db_name != DATABASE:
        raise SystemExit(f"refused: {settings.db_name} is not the isolated database")
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            if command == "seed":
                result = await seed(db, settings, *args)
            elif command == "items":
                result = await items(db)
            elif command == "monitor":
                interval = int(args[2]) if len(args) > 2 else 60
                result = await monitor(db, int(args[0]), args[1] == "on", interval)
            elif command == "relax":
                result = await relax(db, int(args[0]))
            else:
                result = await state(db, settings)
    finally:
        await engine.dispose()
    print(json.dumps(result, default=str, ensure_ascii=False))


asyncio.run(main(*sys.argv[1:]))
