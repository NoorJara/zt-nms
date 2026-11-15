"""Items the operator defines by hand: an SNMP OID with a name, a unit and an interval.

They are catalog items like any other (``origin = 'custom'``): the same poller reads them, the same
history stores them and the same alert rules judge them, by their metric key ``custom.<name>``. The
discovery never marks them as gone. This is not a template: an item belongs to ONE node; "for a
batch" means a copy on each node of the batch that needs it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import BatchCustomItem, CatalogItem, MonitoredItem, Node
from ztnms.core.policy import Category

CATEGORY = "custom"  # the catalog category of these items
VALUE_TYPES = ("gauge", "counter32", "counter64", "text")
VALUE_TYPE_LABELS = {
    "gauge": "Gauge (valor que sube y baja)",
    "counter32": "Contador de 32 bits",
    "counter64": "Contador de 64 bits",
    "text": "Texto",
}
MIN_INTERVAL_S, MAX_INTERVAL_S = 30, 86_400
_OID = re.compile(r"^\.?\d+(\.\d+){2,}$")
# Categories no profile covers: an item for them is applied to every node of the batch.
UNCOVERED = ("procesos", "eigrp")


class CustomItemError(Exception):
    """User-facing validation error (Spanish)."""


@dataclass(frozen=True, slots=True)
class ItemSpec:
    name: str
    oid: str
    value_type: str
    unit: str | None
    interval_s: int

    @property
    def metric_key(self) -> str:
        return metric_key(self.name)


def slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    base = re.sub(r"^[^a-z]+", "", base)  # a metric key starts with a letter
    return base[:50]


def metric_key(name: str) -> str:
    return f"{CATEGORY}.{slug(name)}"


def validate(name: str, oid: str, value_type: str, unit: str, interval: str | int) -> ItemSpec:
    if not slug(name):
        raise CustomItemError("Ponga un nombre descriptivo (letras y números).")
    if len(name.strip()) > 80:
        raise CustomItemError("El nombre admite hasta 80 caracteres.")
    if not _OID.match(oid.strip()):
        raise CustomItemError("El OID debe ser numérico, como 1.3.6.1.2.1.25.3.3.1.2.")
    if value_type not in VALUE_TYPES:
        raise CustomItemError(f"Tipo de valor desconocido ({', '.join(VALUE_TYPES)}).")
    try:
        seconds = int(interval)
    except (TypeError, ValueError):
        raise CustomItemError("El intervalo debe ser un número de segundos.") from None
    if not MIN_INTERVAL_S <= seconds <= MAX_INTERVAL_S:
        raise CustomItemError(
            f"El intervalo debe estar entre {MIN_INTERVAL_S} y {MAX_INTERVAL_S} s."
        )
    return ItemSpec(
        name.strip(), oid.strip().lstrip("."), value_type, unit.strip()[:16] or None, seconds
    )


async def add_to_node(
    db: AsyncSession, node: Node, spec: ItemSpec, *, user_id: int | None
) -> CatalogItem | None:
    """Create the item on the node (and start monitoring it). None when the node already has it."""
    found = (
        await db.execute(
            select(CatalogItem.id).where(
                CatalogItem.node_id == node.id,
                CatalogItem.metric_key == spec.metric_key,
                CatalogItem.instance == "",
            )
        )
    ).scalar_one_or_none()
    if found is not None:
        return None
    item = CatalogItem(
        node_id=node.id,
        category=CATEGORY,
        metric_key=spec.metric_key,
        instance="",
        oid=spec.oid,
        value_type=spec.value_type,
        unit=spec.unit,
        recommended=False,
        suggested_interval_s=spec.interval_s,
        origin="custom",
        attrs={"label": spec.name},
    )
    db.add(item)
    await db.flush()
    db.add(
        MonitoredItem(
            catalog_item_id=item.id,
            interval_s=spec.interval_s,
            enabled=True,
            origin="manual",  # defined and switched on by the operator
            created_by=user_id,
        )
    )
    await db.flush()
    return item


async def _has_category(db: AsyncSession, node_id: int, category: str) -> bool:
    return (
        await db.execute(
            select(CatalogItem.id)
            .where(
                CatalogItem.node_id == node_id,
                CatalogItem.category == category,
                CatalogItem.origin == "discovery",
                CatalogItem.gone_at.is_(None),
            )
            .limit(1)
        )
    ).first() is not None


async def apply_batch_items(db: AsyncSession, node: Node) -> int:
    """The items defined for this node's import batch, on the nodes that need them: those whose
    catalog has NOT discovered the category the item covers (a category no profile covers, such as
    processes or EIGRP, always needs it). Returns how many were created."""
    batch = (node.attrs or {}).get("import_batch")
    if not batch:
        return 0
    items = (
        await db.execute(select(BatchCustomItem).where(BatchCustomItem.batch == str(batch)))
    ).scalars()
    created = 0
    for row in items:
        gap = (row.gap_category or "").lower()
        if gap in {c.value for c in Category} and await _has_category(db, node.id, gap):
            continue  # the catalog already covers it: not needed here
        spec = ItemSpec(row.name, row.oid, row.value_type, row.unit, row.interval_s)
        if await add_to_node(db, node, spec, user_id=row.created_by) is not None:
            created += 1
    return created
