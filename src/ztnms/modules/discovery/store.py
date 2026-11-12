"""Persist a discovery result: components and catalog items of a node, with history (ARCHITECTURE
4.4-4.6).

- Components are matched by (kind, key); a changed SNMP index is a renumbering (e.g. ifIndex),
  not a new component. A component no longer seen is closed (``valid_to``), never deleted.
- Catalog items are matched by (metric, instance); one no longer seen gets ``gone_at`` (its
  monitored item, if any, stays for history).
- "No longer seen" only counts for tables really read this time: tables skipped by policy, not
  reached (budget) or that failed keep what they had.
- Activation (:func:`activate`): with catalog mode ``auto`` the recommended items without a
  monitored item are activated; with ``ask`` nothing is.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import CatalogItem, MonitoredItem, NodeComponent
from ztnms.core.policy import CatalogMode, EffectivePolicy
from ztnms.modules.discovery.engine import DiscoveryResult

READ_OK = ("found", "absent")


def _jsonable(attrs: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in attrs.items() if v is None or isinstance(v, str | int | float | bool)}


async def store_result(
    db: AsyncSession, node_id: int, result: DiscoveryResult, policy: EffectivePolicy
) -> dict[str, Any]:
    now = datetime.now(UTC)
    read_tables = {t for t, status in result.tables.items() if status in READ_OK}
    summary: dict[str, Any] = {
        "new_components": [],
        "gone_components": [],
        "renumbered": [],
        "new_items": 0,
        "gone_items": 0,
    }

    current = {
        (c.kind, c.key): c
        for c in (
            await db.execute(
                select(NodeComponent).where(
                    NodeComponent.node_id == node_id, NodeComponent.valid_to.is_(None)
                )
            )
        ).scalars()
    }
    first_run = not current
    seen: set[tuple[str, str]] = set()
    for draft in result.components:
        ident = (draft.kind, draft.key)
        seen.add(ident)
        attrs = {**_jsonable(draft.attrs), "_table": draft.table}
        row = current.get(ident)
        if row is None:
            row = NodeComponent(
                node_id=node_id,
                kind=draft.kind,
                key=draft.key,
                snmp_index=draft.snmp_index,
                name=draft.name,
                attrs=attrs,
                valid_from=now,
                last_seen_at=now,
            )
            db.add(row)
            current[ident] = row
            if not first_run:
                summary["new_components"].append(f"{draft.kind}:{draft.key}")
        else:
            if row.snmp_index != draft.snmp_index:
                summary["renumbered"].append(
                    f"{draft.kind}:{draft.key} ({row.snmp_index} → {draft.snmp_index})"
                )
                row.snmp_index = draft.snmp_index
            row.name = draft.name
            row.attrs = attrs
            row.last_seen_at = now
    for ident, row in current.items():
        if ident in seen or row.id is None:
            continue
        if (row.attrs or {}).get("_table") in read_tables:
            row.valid_to = now
            summary["gone_components"].append(f"{row.kind}:{row.key}")
    await db.flush()

    items = {
        (i.metric_key, i.instance): i
        for i in (
            await db.execute(select(CatalogItem).where(CatalogItem.node_id == node_id))
        ).scalars()
    }
    seen_items: set[tuple[str, str]] = set()
    for idraft in result.items:
        ident = (idraft.metric_key, idraft.instance)
        seen_items.add(ident)
        comp = current.get(idraft.component) if idraft.component else None
        interval = idraft.interval_s or policy.interval_for(idraft.category)
        attrs = dict(idraft.attrs)
        item = items.get(ident)
        if item is None:
            item = CatalogItem(
                node_id=node_id,
                category=idraft.category,
                metric_key=idraft.metric_key,
                instance=idraft.instance,
                discovered_at=now,
            )
            db.add(item)
            items[ident] = item
            if not first_run:
                summary["new_items"] += 1
        item.component_id = comp.id if comp is not None else None
        item.category = idraft.category
        item.oid = idraft.oid
        item.value_type = idraft.value_type
        item.unit = idraft.unit
        item.recommended = idraft.recommended
        item.suggested_interval_s = interval
        item.attrs = attrs
        item.last_seen_at = now
        item.gone_at = None
    for ident, old in items.items():
        if ident in seen_items or old.gone_at is not None:
            continue
        if (old.attrs or {}).get("table") in read_tables:
            old.gone_at = now
            summary["gone_items"] += 1
    await db.flush()
    summary["counts"] = result.counts()
    return summary


async def activate(
    db: AsyncSession, node_id: int, policy: EffectivePolicy, *, user_id: int | None = None
) -> int:
    """Catalog mode ``auto``: create monitored items for recommended items that have none (an item
    the operator deactivated keeps its disabled monitored item and is not re-activated)."""
    if policy.catalog_mode is not CatalogMode.AUTO:
        return 0
    have = select(MonitoredItem.catalog_item_id)
    rows = (
        await db.execute(
            select(CatalogItem).where(
                CatalogItem.node_id == node_id,
                CatalogItem.recommended.is_(True),
                CatalogItem.gone_at.is_(None),
                CatalogItem.id.not_in(have),
            )
        )
    ).scalars()
    created = 0
    for item in rows:
        db.add(
            MonitoredItem(
                catalog_item_id=item.id,
                interval_s=item.suggested_interval_s,
                enabled=True,
                origin="auto",
                created_by=user_id,
            )
        )
        created += 1
    await db.flush()
    return created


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
