"""Operational events for the home panel (ADR-033): node added, discovery, status changes, LLDP.

Not an audit log (who did what is ``core.audit``): these are things that HAPPENED on the network
or in the pipeline. Written in the caller's transaction; pruned by retention.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import Event, Node, Site

KINDS = {
    "node_added": "Nodo agregado",
    "node_updated": "Nodo actualizado",
    "discovery": "Discovery",
    "discovery.change": "Cambios de discovery",
    "status": "Cambio de estado",
    "lldp": "Vecinos LLDP",
}


async def node_ref(db: AsyncSession, node: Node) -> dict[str, Any]:
    """What an event keeps about its node so the detail stays readable after the node is deleted
    (the event only holds a foreign key that becomes NULL)."""
    site = await db.get(Site, node.site_id) if node.site_id else None
    return {
        "id": node.id,
        "ip": str(node.mgmt_ip),
        "name": node.shown_name,
        "site": (site.nemonico or site.name) if site else None,
        "vendor": node.vendor,
        "model": node.model,
    }


def event_ident(event: Event, node: Node | None) -> dict[str, Any]:
    """Which equipment an event is about, for every screen that lists events.

    The name is the one the event KEPT when it happened (``data.node.name``); an old event that kept
    none shows the node's current name and says so (``name_is_current``); when the node is gone the
    event's own record is what remains. ``current_name`` is set when the node was renamed since, so
    the screens can say «hoy: …» next to the historical name."""
    from ztnms.core.names import clean_name

    ref = (event.data or {}).get("node")
    ref = ref if isinstance(ref, dict) else {}
    kept = clean_name(str(ref.get("name") or "")) if ref.get("name") else None
    live_name = node.shown_name if node is not None else None
    ip = str(ref.get("ip") or "") or (str(node.mgmt_ip) if node is not None else "")
    name: str | None = kept or live_name
    is_current = not kept and bool(live_name)
    return {
        "id": node.id if node is not None else None,
        "name": name,
        "ip": ip or None,
        "name_is_current": is_current,
        "current_name": live_name if (kept and live_name and live_name != kept) else None,
        "deleted": node is None and event.node_id is None and bool(ref or name),
        "has_node": node is not None,
    }


async def emit(
    db: AsyncSession,
    kind: str,
    message: str,
    *,
    node_id: int | None = None,
    severity: str = "info",
    data: dict[str, Any] | None = None,
) -> None:
    db.add(
        Event(
            kind=kind[:32],
            severity=severity if severity in {"info", "warn", "error"} else "info",
            node_id=node_id,
            message=message[:500],
            data=data or {},
        )
    )


async def purge(db: AsyncSession, retention_days: int) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    result = await db.execute(delete(Event).where(Event.at < cutoff))
    return int(getattr(result, "rowcount", 0) or 0)
