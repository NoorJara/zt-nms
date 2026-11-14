"""The internal node ``zt-nms-self`` (M9, ADR-042): where the system's own metrics live.

It is an ordinary ``node`` row (so the series, the alert engine and the data views work unchanged)
marked ``origin = 'internal'``; its catalog/monitored items are marked ``origin = 'internal'`` and
are fed by code, never by SNMP. It is NOT a network node: every list, count, poll, status check,
export and graph of real nodes excludes ``origin = 'internal'`` (see ``Node.is_internal`` and
:func:`real_nodes`). Its management address is a loopback one nothing ever connects to.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import CatalogItem, MonitoredItem, Node, Site

SELF_NAME = "zt-nms-self"
SELF_IP = "127.0.0.254"  # loopback: never polled, never connected to
SELF_SITE = "zt-nms-self"
INTERNAL = "internal"
SYSTEM_INTERVAL_S = 60


def real_nodes(stmt: Any) -> Any:
    """Restrict a ``select`` whose FROM includes ``Node`` to the network's real nodes."""
    return stmt.where(Node.origin != INTERNAL)


async def ensure_self_node(db: AsyncSession) -> Node:
    """The internal node (created on first use). Idempotent."""
    node = (await db.execute(select(Node).where(Node.origin == INTERNAL))).scalars().first()
    if node is not None:
        return node
    site = (await db.execute(select(Site).where(Site.name == SELF_SITE))).scalar_one_or_none()
    if site is None:
        site = Site(name=SELF_SITE, attrs={"internal": True})
        db.add(site)
        await db.flush()
    node = Node(
        origin=INTERNAL,
        verification="confirmed",
        site_id=site.id,
        mgmt_ip=SELF_IP,
        sys_name=SELF_NAME,
        display_name=SELF_NAME,
        role="otro",
        vendor="zt-nms",
        status="ok",
        mon_status="unmonitored",  # the node-down rule never applies to it
        attrs={"internal": True},
    )
    db.add(node)
    await db.flush()
    return node


async def ensure_item(
    db: AsyncSession,
    node_id: int,
    metric_key: str,
    *,
    unit: str | None = None,
    instance: str = "",
    cache: dict[tuple[str, str], tuple[int, int]] | None = None,
) -> tuple[int, int]:
    """(catalog_item id, monitored_item id) of an internal metric, created on first use."""
    key = (metric_key, instance)
    if cache is not None and key in cache:
        return cache[key]
    item = (
        await db.execute(
            select(CatalogItem).where(
                CatalogItem.node_id == node_id,
                CatalogItem.metric_key == metric_key,
                CatalogItem.instance == instance,
            )
        )
    ).scalar_one_or_none()
    if item is None:
        item = CatalogItem(
            node_id=node_id,
            category="base",
            metric_key=metric_key,
            instance=instance,
            oid=f"internal:{metric_key}",
            value_type="gauge",
            unit=unit,
            recommended=False,
            suggested_interval_s=SYSTEM_INTERVAL_S,
            attrs={"internal": True},
        )
        db.add(item)
        await db.flush()
    mon = (
        await db.execute(select(MonitoredItem).where(MonitoredItem.catalog_item_id == item.id))
    ).scalar_one_or_none()
    if mon is None:
        mon = MonitoredItem(
            catalog_item_id=item.id, interval_s=SYSTEM_INTERVAL_S, enabled=True, origin=INTERNAL
        )
        db.add(mon)
        await db.flush()
    ids = (item.id, mon.id)
    if cache is not None:
        cache[key] = ids
    return ids
