"""Interfaces of one node for its detail page: a summary (total / active / with errors / degraded
optical power) and the table those counters filter. Read-only over what discovery and the poller
already stored; the definitions are the dashboard's, restricted to one node.

* **active**         operationally up at the last discovery (``oper == 1``);
* **errors**         the poller's last fresh reading of an error/discard counter is above zero;
* **degraded_power** the interface's optic is outside its OWN warning limits (last fresh reading).

``errors`` / ``degraded_power`` are ``None`` (not zero) while nothing of that kind is polled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

FILTERS = ("all", "active", "errors", "degraded_power")
ERROR_KEYS = frozenset({"if.in_errors", "if.out_errors", "if.in_discards", "if.out_discards"})
OPTIC_KEYS = frozenset({"optic.rx_power", "optic.tx_power"})


@dataclass(slots=True)
class IfRow:
    name: str
    alias: str
    descr: str
    admin: int | None
    oper: int | None
    speed_mbps: int | None
    active: bool
    errors: bool | None  # None: this interface has no polled error counters
    degraded_power: bool | None  # None: no polled optic for this interface
    rx: float | None = None
    tx: float | None = None


@dataclass(slots=True)
class Summary:
    total: int
    active: int
    errors: int | None
    degraded_power: int | None
    rows: list[IfRow] = field(default_factory=list)

    def counts(self) -> dict[str, int | None]:
        return {
            "all": self.total,
            "active": self.active,
            "errors": self.errors,
            "degraded_power": self.degraded_power,
        }


def normalize_filter(value: str | None) -> str:
    """A known filter, or ``all``. The same filter twice means "clear it" (decided by the page)."""
    return value if value in FILTERS else "all"


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _outside(value: float, thresholds: dict[str, Any]) -> bool:
    low, high = thresholds.get("warn_low"), thresholds.get("warn_high")
    return (low is not None and value < float(low)) or (high is not None and value > float(high))


async def summary(db: AsyncSession, node_id: int) -> Summary:
    comps = (
        await db.execute(
            text(
                "SELECT key, attrs FROM node_component WHERE node_id = :n AND kind = 'interface' "
                "AND valid_to IS NULL ORDER BY key"
            ),
            {"n": node_id},
        )
    ).all()
    live = (
        await db.execute(
            text(
                "SELECT c.metric_key, c.instance, m.last_value, c.attrs->'thresholds' AS th "
                "FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id "
                "WHERE c.node_id = :n AND m.enabled AND c.gone_at IS NULL "
                "AND m.last_at > now() - interval '30 minutes'"  # same freshness as the dashboard
            ),
            {"n": node_id},
        )
    ).all()
    error_seen: set[str] = set()  # interfaces with polled error counters
    error_bad: set[str] = set()
    optic_seen: set[str] = set()
    optic_bad: set[str] = set()
    power: dict[tuple[str, str], float] = {}
    for metric, instance, value, thresholds in live:
        if value is None:
            continue
        iface = (instance or "").split(" ")[0].lower()
        if metric in ERROR_KEYS:
            error_seen.add((instance or "").lower())
            if value > 0:
                error_bad.add((instance or "").lower())
        elif metric in OPTIC_KEYS:
            optic_seen.add(iface)
            if thresholds and _outside(float(value), thresholds):
                optic_bad.add(iface)
            power[(iface, "rx" if metric.endswith("rx_power") else "tx")] = float(value)
    rows: list[IfRow] = []
    for key, attrs in comps:
        attrs = attrs or {}
        low = key.lower()
        oper = _int(attrs.get("oper"))
        speed = _int(attrs.get("high_speed")) or (
            (_int(attrs.get("speed")) or 0) // 1_000_000 or None
        )
        rows.append(
            IfRow(
                name=key,
                alias=str(attrs.get("alias") or ""),
                descr=str(attrs.get("descr") or ""),
                admin=_int(attrs.get("admin")),
                oper=oper,
                speed_mbps=speed,
                active=oper == 1,
                errors=(low in error_bad) if low in error_seen else None,
                degraded_power=(low in optic_bad) if low in optic_seen else None,
                rx=power.get((low, "rx")),
                tx=power.get((low, "tx")),
            )
        )
    return Summary(
        total=len(rows),
        active=sum(r.active for r in rows),
        errors=sum(bool(r.errors) for r in rows) if error_seen else None,
        degraded_power=sum(bool(r.degraded_power) for r in rows) if optic_seen else None,
        rows=rows,
    )


def apply_filter(rows: list[IfRow], name: str) -> list[IfRow]:
    if name == "active":
        return [r for r in rows if r.active]
    if name == "errors":
        return [r for r in rows if r.errors]
    if name == "degraded_power":
        return [r for r in rows if r.degraded_power]
    return rows
