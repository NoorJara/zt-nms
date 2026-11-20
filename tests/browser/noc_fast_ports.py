"""Shorten the two L2 item intervals in the disposable database for a live alert cycle."""

import asyncio

from sqlalchemy import select

from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node


async def main() -> None:
    settings = Settings()
    assert settings.db_name.startswith("ztnms_noc_browser_")
    expected = {
        ("PE-RAN-LAB1", "GigabitEthernet0/8/1"),
        ("CSG-ATN-LAB-TXL03", "GigabitEthernet0/2/0"),
    }
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = (
                await db.execute(
                    select(MonitoredItem, Node.display_name, CatalogItem.instance)
                    .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .join(Node, Node.id == CatalogItem.node_id)
                    .where(CatalogItem.metric_key == "if.oper_status", MonitoredItem.enabled)
                )
            ).all()
            selected = [(item, name, port) for item, name, port in rows if (name, port) in expected]
            assert {(name, port) for _, name, port in selected} == expected
            assert len(selected) == 2
            for item, _, _ in selected:
                item.interval_s = 30
            await db.commit()
    finally:
        await engine.dispose()


asyncio.run(main())
