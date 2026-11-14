"""Reads the internal node's latest values and judges each subsystem (M9, ADR-042).

The levels are the ones the alerts use (``LAG_CYCLES``, ``POOL_PCT``, ...): a subsystem is
``ok``, ``degraded`` or ``unknown`` (no data yet). The API answers 503 when any is degraded.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

LAG_CYCLES = 2.0  # poller more than this many cycles behind
UNREACHABLE_SPIKE = 10  # nodes unreachable at once
POOL_PCT = 80.0  # database connections over this % of max_connections
TRAPD_SILENT_S = 300.0  # no trap for this long while nodes could send traps
STALE_S = 180.0  # a source that has not reported for this long is not alive
COLLECTOR_STALE_S = 300.0

SUBSYSTEMS = ("poller", "db", "trapd", "discovery")


async def latest_values(db: AsyncSession) -> tuple[dict[str, float], datetime | None]:
    """``{metric_key: last_value}`` of the internal node and the time of the newest reading."""
    rows = (
        await db.execute(
            text(
                "SELECT c.metric_key, m.last_value, m.last_at FROM monitored_item m "
                "JOIN catalog_item c ON c.id = m.catalog_item_id "
                "JOIN node n ON n.id = c.node_id "
                "WHERE n.origin = 'internal' AND m.origin = 'internal' AND c.gone_at IS NULL "
                "AND m.last_value IS NOT NULL"
            )
        )
    ).all()
    values = {k: float(v) for k, v, _at in rows}
    newest = max((at for _k, _v, at in rows), default=None)
    return values, newest


def _group(values: dict[str, float]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {s: {} for s in SUBSYSTEMS}
    for key, value in values.items():
        parts = key.split(".", 2)  # system.<subsystem>.<name>
        if len(parts) == 3 and parts[1] in out:
            out[parts[1]][parts[2]] = value
    return out


def judge(subsystem: str, m: dict[str, float]) -> tuple[str, list[str]]:
    """(status, reasons) of one subsystem from its metrics."""
    if not m:
        return "unknown", ["sin datos todavía"]
    reasons: list[str] = []
    if subsystem == "poller":
        if m.get("monitored_items", 0) > 0 and m.get("last_cycle_age_s", 0) > STALE_S:
            reasons.append("el poller no completa ciclos")
        if m.get("lag_cycles", 0) > LAG_CYCLES:
            reasons.append(f"atraso de {m['lag_cycles']:.1f} ciclos (máx. {LAG_CYCLES:.0f})")
        if m.get("unreachable_nodes", 0) >= UNREACHABLE_SPIKE:
            reasons.append(f"{int(m['unreachable_nodes'])} nodos inalcanzables")
    elif subsystem == "db":
        if m.get("connections_pct", 0) > POOL_PCT:
            reasons.append(f"conexiones al {m['connections_pct']:.0f} % del máximo")
    elif subsystem == "trapd" and m.get("expected_sources", 0) > 0:
        if m.get("stats_age_s", 0) > STALE_S:
            reasons.append("el receptor de traps no reporta")
        elif m.get("silent_s", 0) > TRAPD_SILENT_S:
            reasons.append(f"sin recibir traps hace {m['silent_s'] / 60:.0f} min")
    return ("degraded" if reasons else "ok"), reasons


async def report(db: AsyncSession) -> dict[str, Any]:
    """The structured health of the system (what ``/api/v1/system/health`` returns)."""
    values, newest = await latest_values(db)
    now = datetime.now(UTC)
    age = (now - newest).total_seconds() if newest else None
    grouped = _group(values)
    subsystems: dict[str, Any] = {}
    for name in SUBSYSTEMS:
        status, reasons = judge(name, grouped[name])
        subsystems[name] = {"status": status, "reasons": reasons, "metrics": grouped[name]}
    if newest is None:
        overall = "unknown"
    elif age is not None and age > COLLECTOR_STALE_S:
        overall = "degraded"
        subsystems["collector"] = {
            "status": "degraded",
            "reasons": [f"el colector no escribe desde hace {age / 60:.0f} min"],
            "metrics": {},
        }
    else:
        overall = (
            "degraded" if any(s["status"] == "degraded" for s in subsystems.values()) else "ok"
        )
    return {
        "status": overall,
        "generated_at": now.isoformat(),
        "collector": {
            "last_at": newest.isoformat() if newest else None,
            "age_s": round(age, 1) if age is not None else None,
        },
        "subsystems": subsystems,
    }
