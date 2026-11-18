"""One activated interface of the browser check falls (its catalog flag and its next sample) and the
alert evaluator runs, as the poller and the evaluator would after the activation.
usage: python -m tests.browser.iface_fall   (prints the node IP and the interface)"""

import asyncio
from datetime import UTC, datetime

from sqlalchemy import func, select

from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, NodeComponent
from ztnms.modules.alerting.evaluator import Evaluator


async def main() -> None:
    engine = create_engine(Settings(), pool_size=2)
    factory = create_session_factory(engine)
    try:
        async with factory() as db:
            row = (
                await db.execute(
                    select(MonitoredItem, CatalogItem, NodeComponent, func.host(Node.mgmt_ip))
                    .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .join(NodeComponent, NodeComponent.id == CatalogItem.component_id)
                    .join(Node, Node.id == CatalogItem.node_id)
                    .where(
                        CatalogItem.metric_key == "if.oper_status",
                        NodeComponent.attrs["alias"].astext.like("%Six_XG0%"),
                    )
                    .limit(1)
                )
            ).first()
            assert row is not None, "no activated interface to bring down"
            mon, _item, comp, ip = row
            comp.attrs = {**(comp.attrs or {}), "oper": 2, "up": False}
            mon.last_text, mon.last_value = "down", 2.0
            mon.last_at = mon.last_polled_at = datetime.now(UTC)
            mon.last_error = None
            await db.commit()
            print(ip, comp.name)
        await Evaluator(factory).run_once()
    finally:
        await engine.dispose()


asyncio.run(main())
