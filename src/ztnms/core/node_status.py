"""Current CPU / RAM / uptime / temperature of one node, from the poller's LAST readings
(``monitored_item.last_value``): nothing is queried on the network and nothing is invented. A
reading older than ``FRESH_MIN`` minutes, or an item that does not exist for the node, is "N/A".

Severity: the discovered limits of the sensor win (``thresholds`` of the catalog item); otherwise
the generic levels below. When a node reports several items of a kind (several boards, several
sensors) the WORST one is shown and the others are listed in the tooltip.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

FRESH_MIN = 15
LEVELS = {  # generic levels when the device gives none: (warning, critical)
    "cpu": (85.0, 95.0),
    "mem": (90.0, 97.0),
    "temp": (65.0, 80.0),  # degrees Celsius
}
MEM_USED = "mem.used"  # RAM reported as "used" (HOST-RESOURCES, Cisco mempool): % = used / total
METRICS = {
    "cpu": "cpu.usage",
    "mem": "mem.usage",
    "uptime": "sys.uptime",
    "temp": "sensor.temperature",
}
LABELS = {"cpu": "CPU", "mem": "RAM", "uptime": "Uptime", "temp": "Temperatura"}


@dataclass(slots=True)
class Tile:
    key: str
    label: str
    state: str = "na"  # ok | warn | down | na
    text: str = "N/A"
    detail: str = ""
    items: list[tuple[str, float]] = field(default_factory=list)


def severity(key: str, value: float, thresholds: dict[str, Any] | None = None) -> str:
    """ok / warn / down for a value of ``key`` (cpu, mem, temp)."""
    warn, crit = LEVELS[key]
    if key == "temp" and thresholds:
        high_warn, high_alarm = thresholds.get("warn_high"), thresholds.get("alarm_high")
        warn = float(high_warn) if high_warn is not None else warn
        crit = float(high_alarm) if high_alarm is not None else crit
    if value >= crit:
        return "down"
    return "warn" if value >= warn else "ok"


def _total(thresholds: dict[str, Any] | None, used_at_discovery: Any) -> float | None:
    """Size of a memory pool: ``size`` (HOST-RESOURCES) or used + free as seen at discovery (the
    total of a pool is constant, only the split moves)."""
    if not thresholds:
        return None
    if thresholds.get("size"):
        return float(thresholds["size"])
    if thresholds.get("free") is not None and used_at_discovery is not None:
        return float(used_at_discovery) + float(thresholds["free"])
    return None


def format_uptime(seconds: float) -> str:
    s = int(seconds)
    days, rest = divmod(s, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days} d {hours} h"
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


async def status_tiles(db: AsyncSession, node_id: int) -> list[Tile]:
    rows = (
        await db.execute(
            text(
                "SELECT c.metric_key, c.instance, m.last_value, c.attrs->'thresholds' AS th, "
                "c.attrs->'value_at_discovery' AS v0 "
                "FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id "
                "WHERE c.node_id = :n AND m.enabled AND c.gone_at IS NULL "
                "AND c.metric_key = ANY(:keys) AND m.last_value IS NOT NULL "
                "AND m.last_at > now() - make_interval(mins => :fresh)"
            ),
            {"n": node_id, "keys": [*METRICS.values(), MEM_USED], "fresh": FRESH_MIN},
        )
    ).all()
    by_metric: dict[str, list[tuple[str, float, dict[str, Any] | None]]] = {}
    for metric, instance, value, th, v0 in rows:
        if metric == MEM_USED:  # RAM as bytes/units used: turn it into a percentage when the
            total = _total(th, v0)  # pool size is known (it does not change between readings)
            if total:
                by_metric.setdefault(METRICS["mem"], []).append(
                    (instance or "", min(100.0, float(value) / total * 100.0), None)
                )
            continue
        by_metric.setdefault(metric, []).append((instance or "", float(value), th))
    tiles: list[Tile] = []
    for key, metric in METRICS.items():
        tile = Tile(key, LABELS[key])
        found = by_metric.get(metric)
        if found:
            if key == "uptime":
                _inst, value, _th = found[0]
                tile.state, tile.text = "ok", format_uptime(value)
                tile.detail = f"{int(value)} s desde el último reinicio"
                if value < 3600:
                    tile.state, tile.detail = "warn", "reinicio reciente (menos de 1 h)"
            else:
                graded = [(i, v, severity(key, v, th)) for i, v, th in found]
                order = {"down": 2, "warn": 1, "ok": 0}
                inst, value, state = max(graded, key=lambda g: (order[g[2]], g[1]))
                unit = "%" if key in ("cpu", "mem") else " °C"
                tile.state, tile.text = state, f"{value:.0f}{unit}"
                tile.items = [(i, v) for i, v, _s in graded]
                tile.detail = f"{inst}: {value:.1f}{unit}" + (
                    f" (peor de {len(graded)})" if len(graded) > 1 else ""
                )
        tiles.append(tile)
    return tiles
