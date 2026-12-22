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


def _trapd(values: dict[str, float]) -> dict[str, float]:
    return {k.removeprefix("system.trapd."): v for k, v in values.items() if "trapd." in k}


def _receiver_down(values: dict[str, float]) -> bool | None:
    m = _trapd(values)
    if not m or m.get("starting"):
        return None
    return health.receiver_problem(m) is not None


def _storage(values: dict[str, float]) -> dict[str, float]:
    return {k.removeprefix("system.storage."): v for k, v in values.items() if "storage." in k}


@dataclass(frozen=True, slots=True)
class Notice:
    kind: str  # the event kind (what the feed and the tests look for)
    active: Callable[[dict[str, float]], bool | None]  # None: cannot tell, leave it as it is
    on: Callable[[dict[str, float]], str]
    off: str
    # set when what the kind means changed: a notice opened with another meaning is closed
    # saying so, never as a recovery nobody observed
    meaning: str = ""
    superseded: str = ""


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
        "system.storage.disk_low",
        lambda v: (health.disk_problem(_storage(v)) is not None) if _storage(v) else None,
        lambda v: health.disk_problem(_storage(v)) or "",
        "El espacio libre en disco volvió a un nivel normal",
    ),
    Notice(
        "system.storage.backup",
        lambda v: (health.backup_problem(_storage(v)) is not None) if _storage(v) else None,
        lambda v: health.backup_problem(_storage(v)) or "",
        "Los respaldos volvieron a funcionar",
    ),
    Notice(
        "system.storage.retention",
        # not reported at all (an older collector): unknown, so an open notice stays as it is
        lambda v: (
            health.retention_problem(_storage(v)) is not None
            if "retention_readable" in _storage(v)
            else None
        ),
        lambda v: health.retention_problem(_storage(v)) or "",
        "La purga automática de métricas volvió a funcionar",
    ),
    Notice(
        "system.trapd.silent",  # the kind keeps its old name; it means "receiver down" (ADR-113)
        _receiver_down,
        lambda v: health.receiver_problem(_trapd(v)) or "",
        "El receptor de traps volvió a funcionar",
        meaning="receiver_down",
        superseded="Aviso anterior cerrado: la falta de traps ya no se considera un problema",
    ),
)


async def _open(db: AsyncSession, kind: str) -> Event | None:
    last = (
        await db.execute(
            select(Event)
            .where(Event.kind == kind)
            .order_by(Event.at.desc(), Event.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return last if last and last.data.get("state") == "active" else None


async def evaluate(db: AsyncSession, node_id: int, values: dict[str, float]) -> list[str]:
    """Write the notices whose state changed; returns their kinds (activations and recoveries)."""
    written: list[str] = []

    async def write(n: Notice, message: str, severity: str, state: str) -> None:
        # "closed": the notice no longer applies; nobody observed a recovery
        data = {"state": state, **({"meaning": n.meaning} if n.meaning else {})}
        await emit(db, n.kind, f"Sistema: {message}", node_id=node_id, severity=severity, data=data)
        written.append(n.kind)

    for n in NOTICES:
        cond, last = n.active(values), await _open(db, n.kind)
        if cond is None:
            continue
        if last is not None and n.meaning and last.data.get("meaning") != n.meaning:
            await write(n, n.superseded, "info", "closed")
            last = None
        if cond and last is None:
            await write(n, n.on(values), "warn", "active")
        elif last is not None and not cond:
            await write(n, n.off, "info", "recovered")
    return written
