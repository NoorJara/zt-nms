"""Self-health EVENTS (M9, ADR-042): three conditions that are worth a line in the event feed but
not an alert. Stateless and restart-safe: whether a condition is "on" is read from the last event of
its kind, so a worker restart never repeats a notice and a recovery is written once."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.events import emit
from ztnms.core.models import Event
from ztnms.modules.selfhealth import health


@dataclass(frozen=True, slots=True)
class Notice:
    kind: str  # the event kind (what the feed and the tests look for)
    active: Callable[[dict[str, float]], bool]
    on: Callable[[dict[str, float]], str]
    off: str


NOTICES = (
    Notice(
        "system.poller.unreachable_spike",
        lambda v: v.get("system.poller.unreachable_nodes", 0) >= health.UNREACHABLE_SPIKE,
        lambda v: f"{int(v['system.poller.unreachable_nodes'])} nodos inalcanzables a la vez",
        "Los nodos inalcanzables bajaron del umbral",
    ),
    Notice(
        "system.db.pool_pressure",
        lambda v: v.get("system.db.connections_pct", 0) > health.POOL_PCT,
        lambda v: f"conexiones a la base al {v['system.db.connections_pct']:.0f} % del máximo",
        "Las conexiones a la base volvieron a un nivel normal",
    ),
    Notice(
        "system.trapd.silent",
        lambda v: (
            v.get("system.trapd.expected_sources", 0) > 0
            and (
                v.get("system.trapd.stats_age_s", 0) > health.STALE_S
                or v.get("system.trapd.silent_s", 0) > health.TRAPD_SILENT_S
            )
        ),
        lambda v: (
            "el receptor de traps no reporta"
            if v.get("system.trapd.stats_age_s", 0) > health.STALE_S
            else f"sin recibir traps hace {v['system.trapd.silent_s'] / 60:.0f} min "
            "con nodos que pueden enviarlos"
        ),
        "El receptor de traps volvió a recibir",
    ),
)


async def _is_on(db: AsyncSession, kind: str) -> bool:
    last = (
        await db.execute(
            select(Event)
            .where(Event.kind == kind)
            .order_by(Event.at.desc(), Event.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return bool(last and last.data.get("state") == "active")


async def evaluate(db: AsyncSession, node_id: int, values: dict[str, float]) -> list[str]:
    """Write the notices whose state changed; returns their kinds (activations and recoveries)."""
    written: list[str] = []
    for n in NOTICES:
        cond, on = n.active(values), await _is_on(db, n.kind)
        if cond and not on:
            await emit(
                db, n.kind, f"Sistema: {n.on(values)}", node_id=node_id, severity="warn",
                data={"state": "active"},
            )  # fmt: skip
            written.append(n.kind)
        elif on and not cond:
            await emit(
                db, n.kind, f"Sistema: {n.off}", node_id=node_id, severity="info",
                data={"state": "recovered"},
            )  # fmt: skip
            written.append(n.kind)
    return written
