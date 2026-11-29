"""Which interface a linkDown alert is about, as far as the catalog can verify it (ADR-091).

An ifIndex alone is not an identity: a device may give it to another interface. The port is the
same one only if exactly one current interface of the node has that ifIndex and its name is the one
the alert saved. Anything else is ambiguous, and an ambiguous port closes nothing."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import Alert, CatalogItem, MonitoredItem, NodeComponent

METRIC = "if.oper_status"


def trap_index(alert: Alert) -> str | None:
    """The ifIndex of an alert opened by a linkDown trap (None for any other alert)."""
    if alert.source != "trap" or alert.detail.get("trap") != "linkDown":
        return None
    index = alert.detail.get("ifindex")
    return None if index is None else str(index)


def unnamed(ifindex: object) -> str:
    return f"ifIndex {ifindex}"


def down_at(alert: Alert) -> datetime:
    """When the last linkDown of the alert arrived: only a reading asked after it can close it."""
    try:
        return datetime.fromisoformat(str(alert.detail["down_at"]))
    except (KeyError, ValueError):
        return alert.last_seen_at


async def interfaces(db: AsyncSession, node_id: int, ifindex: str) -> Sequence[NodeComponent]:
    """The current interfaces of the node that have this ifIndex (normally one)."""
    return (
        await db.scalars(
            select(NodeComponent)
            .where(
                NodeComponent.node_id == node_id,
                NodeComponent.kind == "interface",
                NodeComponent.snmp_index == ifindex,
                NodeComponent.valid_to.is_(None),
            )
            .order_by(NodeComponent.id)
        )
    ).all()


@dataclass(frozen=True, slots=True)
class Port:
    problem: str | None  # why the catalog cannot say it is the same interface
    reading: tuple[MonitoredItem, CatalogItem] | None = None  # its monitored state, if any
    index_only: bool = False  # the alert never knew more than the ifIndex


async def of_alert(db: AsyncSession, alert: Alert) -> Port:
    index = trap_index(alert)
    if index is None or alert.node_id is None:
        return Port("la alarma no identifica un puerto")
    saved = str(alert.detail.get("interface") or unnamed(index))
    found = await interfaces(db, alert.node_id, index)
    if saved == unnamed(index):
        return Port(
            f"al llegar el trap el catálogo no sabía qué interfaz era el ifIndex {index}",
            index_only=True,
        )
    if not found:
        return Port(f"ninguna interfaz del catálogo tiene hoy el ifIndex {index} de {saved}")
    if len(found) > 1:
        return Port(f"varias interfaces del catálogo tienen el ifIndex {index}")
    if found[0].key != saved:
        return Port(
            f"el ifIndex {index} era de {saved} y el catálogo lo asigna hoy a {found[0].key}"
        )
    row = (
        await db.execute(
            select(MonitoredItem, CatalogItem)
            .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
            .where(
                CatalogItem.node_id == alert.node_id,
                CatalogItem.component_id == found[0].id,
                CatalogItem.metric_key == METRIC,
                CatalogItem.gone_at.is_(None),
                MonitoredItem.enabled.is_(True),
            )
            .order_by(MonitoredItem.last_at.desc().nulls_last())
            .limit(1)
        )
    ).first()
    return Port(None, (row[0], row[1]) if row else None)
