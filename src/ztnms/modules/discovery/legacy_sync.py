"""Save an import from another monitoring system and activate its equivalent monitoring (M14).

The equivalence is by OID and only by OID (zero-template: no per-vendor lists). A source item
with a numeric SNMP OID is matched to the node's CATALOG item with that OID, which is what the
node really exposes; nothing is invented. An item that has no OID (an agent item, a PRTG sensor
type) or whose OID the node did not discover is reported with the reason, never guessed.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import (
    CatalogItem,
    LegacyHost,
    LegacyImport,
    LegacyItem,
    MonitoredItem,
    Node,
)
from ztnms.modules.discovery.legacy_import import Row

SNMP_KINDS = {"SNMP_AGENT", "20", "SNMP"}
MIN_INTERVAL, MAX_INTERVAL = 30, 86400
REJECTED_HOST_STATUS = {"conflict", "invalid"}


def _norm(oid: str) -> str:
    return oid.strip().strip(".")


async def persist(
    db: AsyncSession,
    source: str,
    site_id: int | None,
    rows: list[Row],
    actor: str,
    *,
    origin: str = "file",
) -> LegacyImport:
    imp = LegacyImport(source=source, origin=origin, site_id=site_id, created_by=actor[:64])
    db.add(imp)
    await db.flush()
    for row in rows:
        host = LegacyHost(
            import_id=imp.id, reference=row.reference[:160], name=row.name[:160],
            ip=row.ip, status=row.status, reason=row.reason[:300],
        )  # fmt: skip
        db.add(host)
        await db.flush()
        for item in row.items:
            db.add(
                LegacyItem(
                    host_id=host.id,
                    name=item.name[:160],
                    kind=item.kind[:40],
                    oid=item.oid,
                    interval_s=item.interval_s,
                    thresholds=list(item.thresholds),
                    unsupported_thresholds=item.unsupported_thresholds,
                )
            )
    await db.flush()
    await plan(db, imp)
    return imp


async def plan(db: AsyncSession, imp: LegacyImport) -> dict[str, int]:
    """(Re)compute the equivalence of every not-yet-applied item against today's catalogs."""
    hosts = list((await db.scalars(select(LegacyHost).where(LegacyHost.import_id == imp.id))).all())
    ips = {h.ip for h in hosts if h.ip}
    nodes = {
        str(n.mgmt_ip): n.id
        for n in await db.scalars(select(Node).where(func.host(Node.mgmt_ip).in_(ips)))
    }
    for host in hosts:
        # a host the inventory review did not accept (conflicting or invalid) has no equivalent:
        # the node that holds its IP is not proof of identity (A2-05)
        accepted = host.status not in REJECTED_HOST_STATUS
        host.node_id = nodes.get(host.ip or "") if accepted else None
        items = (await db.scalars(select(LegacyItem).where(LegacyItem.host_id == host.id))).all()
        catalog: dict[str, list[int]] = {}
        if host.node_id is not None:
            for cid, oid in await db.execute(
                select(CatalogItem.id, CatalogItem.oid).where(
                    CatalogItem.node_id == host.node_id, CatalogItem.gone_at.is_(None)
                )
            ):
                catalog.setdefault(_norm(oid), []).append(cid)
        for item in items:
            if item.state in ("activated", "already"):
                continue
            item.catalog_item_id = None
            if not accepted:
                item.state = "rejected"
                item.detail = (
                    host.reason or "El equipo no fue aceptado por la revisión del inventario."
                )
            elif item.kind not in SNMP_KINDS or not item.oid:
                item.state = "unsupported"
                item.detail = (
                    f"Ítem de tipo «{item.kind or 'desconocido'}» sin OID SNMP numérico: "
                    "requiere una equivalencia manual."
                )
            elif host.node_id is None:
                item.state = "no_node"
                item.detail = "El equipo no existe en zt-nms: impórtelo primero."
            else:
                oid = _norm(item.oid)
                found = catalog.get(oid) or (
                    catalog.get(oid[:-2]) if oid.endswith(".0") else None
                )  # a scalar's instance suffix
                if not found:
                    item.state = "no_match"
                    item.detail = "El equipo no descubrió ese OID: revise su perfil o credencial."
                elif len(found) > 1:
                    item.state = "ambiguous"
                    item.detail = f"{len(found)} ítems del catálogo comparten ese OID."
                else:
                    item.state, item.detail = "matched", ""
                    item.catalog_item_id = found[0]
    await db.flush()
    return await counts(db, imp)


async def counts(db: AsyncSession, imp: LegacyImport) -> dict[str, int]:
    rows = await db.execute(
        select(LegacyItem.state, func.count())
        .join(LegacyHost, LegacyHost.id == LegacyItem.host_id)
        .where(LegacyHost.import_id == imp.id)
        .group_by(LegacyItem.state)
    )
    return {state: int(n) for state, n in rows}


async def apply(db: AsyncSession, imp: LegacyImport, actor: str) -> dict[str, int]:
    """Activate the matched items (the source's interval when valid). Idempotent."""
    await plan(db, imp)
    items = (
        await db.scalars(
            select(LegacyItem)
            .join(LegacyHost, LegacyHost.id == LegacyItem.host_id)
            .where(LegacyHost.import_id == imp.id, LegacyItem.state == "matched")
        )
    ).all()
    done: Counter[str] = Counter()
    for item in items:
        if item.catalog_item_id is None:  # matched always carries it; keep the invariant explicit
            continue
        cat = await db.get(CatalogItem, item.catalog_item_id)
        mon = await db.scalar(
            select(MonitoredItem).where(MonitoredItem.catalog_item_id == item.catalog_item_id)
        )
        interval = (
            item.interval_s
            if item.interval_s and MIN_INTERVAL <= item.interval_s <= MAX_INTERVAL
            else None
        )
        if mon is None:
            db.add(
                MonitoredItem(
                    catalog_item_id=item.catalog_item_id,
                    interval_s=interval or (cat.suggested_interval_s if cat else 300),
                    enabled=True,
                    origin="manual",  # the operator chose it in the source; the link is legacy_item
                )
            )
            item.state = "activated"
        elif not mon.enabled:
            mon.enabled = True
            item.state = "activated"
        else:
            item.state = "already"
        done[item.state] += 1
    imp.state, imp.applied_at, imp.applied_by = "applied", datetime.now(UTC), actor[:64]
    imp.summary = await counts(db, imp)
    await db.flush()
    return dict(done)
