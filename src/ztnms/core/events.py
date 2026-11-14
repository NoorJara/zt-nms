"""Operational events for the home panel (ADR-033): node added, discovery, status changes, LLDP.

Not an audit log (who did what is ``core.audit``): these are things that HAPPENED on the network
or in the pipeline. Written in the caller's transaction; pruned by retention.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import Event

KINDS = {
    "node_added": "Nodo agregado",
    "discovery": "Discovery",
    "discovery.change": "Cambios de discovery",
    "status": "Cambio de estado",
    "lldp": "Vecinos LLDP",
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
