"""Small read-only previews for the existing managed-node panel."""

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import expected, node_interfaces
from ztnms.core.models import CatalogItem, MonitoredItem
from ztnms.web.routes.data import Row

PREVIEW = 10


def date(value: datetime | None) -> str:
    if value is None:
        return "Sin registro"
    minutes = max(0, int((datetime.now(UTC) - value).total_seconds()) // 60)
    age = f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"
    return f"{value:%Y-%m-%d %H:%M} UTC · hace {age}"


async def catalog(db: AsyncSession, node_id: int) -> list[tuple[CatalogItem, MonitoredItem | None]]:
    rows = await db.execute(
        select(CatalogItem, MonitoredItem)
        .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .where(CatalogItem.node_id == node_id, CatalogItem.gone_at.is_(None))
        .order_by(CatalogItem.category, CatalogItem.instance, CatalogItem.metric_key)
        .limit(PREVIEW)
    )
    return [(item, item_mon) for item, item_mon in rows]


async def interfaces(
    db: AsyncSession, node_id: int
) -> list[tuple[node_interfaces.IfRow, Row | None]]:
    summary = await node_interfaces.summary(db, node_id)
    rows = node_interfaces.apply_filter(summary.rows, "all")[:PREVIEW]
    names = {row.name.casefold() for row in rows}
    if not names:
        return []
    metrics = (
        node_interfaces.ERROR_KEYS
        | node_interfaces.OPTIC_KEYS
        | {
            "if.in_octets",
            "if.out_octets",
            "if.oper_status",
            "if.admin_status",
        }
    )
    samples = await db.execute(
        select(CatalogItem, MonitoredItem)
        .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .where(
            CatalogItem.node_id == node_id,
            CatalogItem.gone_at.is_(None),
            MonitoredItem.enabled.is_(True),
            MonitoredItem.last_at.is_not(None),
            CatalogItem.metric_key.in_(metrics),
            (
                func.lower(CatalogItem.instance).in_(names)
                | func.lower(func.split_part(CatalogItem.instance, " ", 1)).in_(names)
            ),
        )
        .order_by(MonitoredItem.last_at.desc().nulls_last(), CatalogItem.id)
    )
    by_port: dict[str, Row] = {}
    for item, mon in samples:
        name = item.instance.casefold()
        if name not in names:
            name = name.split(" ", 1)[0]
        by_port.setdefault(name, Row(item, mon))
    return [(row, by_port.get(row.name.casefold())) for row in rows]


def capability(item: CatalogItem) -> str:
    key = expected.capability_of(item.category, item.metric_key)
    return next((cap.label for cap in expected.of(item.category) if cap.key == key), item.category)
