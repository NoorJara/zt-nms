"""Catalog queries shared by the web and the modules (ARCHITECTURE 4.4)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import CatalogItem, MonitoredItem


async def catalog_counts(db: AsyncSession, node_id: int) -> dict[str, dict[str, int]]:
    """Per category: total items, recommended, monitored (enabled), gone."""
    out: dict[str, dict[str, int]] = {}
    rows = await db.execute(
        select(CatalogItem, MonitoredItem.enabled)
        .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .where(CatalogItem.node_id == node_id)
    )
    for item, enabled in rows:
        c = out.setdefault(item.category, {"total": 0, "recommended": 0, "monitored": 0, "gone": 0})
        if item.gone_at is not None:
            c["gone"] += 1
            continue
        c["total"] += 1
        c["recommended"] += int(item.recommended)
        c["monitored"] += int(bool(enabled))
    return out
