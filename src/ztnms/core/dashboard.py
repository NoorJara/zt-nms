"""Data of the home panel (ADR-033 E1). Everything is read from what zt-nms already stores plus the
server's own /proc; nothing here talks to a network device.

Interface errors and degraded optics come from the poller's last readings (M6). When nothing is
being polled they are ``None`` (the page says "sin datos"), never an invented number."""

from __future__ import annotations

import asyncio
import os
import shutil
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import Event, Node, NodeComponent

STATUSES = ("up", "down", "warning", "unmonitored")
STARTED = time.time()


async def node_counts(db: AsyncSession) -> dict[str, int]:
    rows = dict(
        (await db.execute(select(Node.mon_status, func.count()).group_by(Node.mon_status))).all()
    )
    out = {s: int(rows.get(s, 0)) for s in STATUSES}
    out["total"] = sum(out.values())
    return out


async def interface_counts(db: AsyncSession) -> dict[str, int | None]:
    base = (
        select(func.count())
        .select_from(NodeComponent)
        .where(NodeComponent.kind == "interface", NodeComponent.valid_to.is_(None))
    )
    total = (await db.execute(base)).scalar_one()
    # "active" = operationally up at the last discovery
    active = (await db.execute(base.where(NodeComponent.attrs["oper"].astext == "1"))).scalar_one()
    errors, degraded = await _live_problems(db)
    return {
        "total": int(total),
        "active": int(active),
        "with_errors": errors,
        "degraded_optics": degraded,
    }


FRESH = "interval '30 minutes'"  # a reading older than this is not "now"
ERROR_METRICS = "('if.in_errors', 'if.out_errors', 'if.in_discards', 'if.out_discards')"
OPTIC_METRICS = "('optic.rx_power', 'optic.tx_power')"
_JOIN = "FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id "
_LIVE = f"WHERE m.enabled AND c.gone_at IS NULL AND m.last_at > now() - {FRESH} "


async def _live_problems(db: AsyncSession) -> tuple[int | None, int | None]:
    """From the poller's last readings: interfaces whose error/discard rate is above zero, and
    optics outside their own (discovered) warning limits. None when nothing is being polled, so
    the page says "sin datos" instead of an invented zero."""
    seen = (
        await db.execute(
            text(
                f"SELECT count(*) FILTER (WHERE c.metric_key IN {ERROR_METRICS}), "
                f"count(*) FILTER (WHERE c.metric_key IN {OPTIC_METRICS}) {_JOIN}{_LIVE}"
            )
        )
    ).one()
    errors: int | None = None
    if seen[0]:
        errors = int(
            (
                await db.execute(
                    text(
                        f"SELECT count(DISTINCT (c.node_id, c.instance)) {_JOIN}{_LIVE}"
                        f"AND m.last_value > 0 AND c.metric_key IN {ERROR_METRICS}"
                    )
                )
            ).scalar_one()
        )
    degraded: int | None = None
    if seen[1]:
        limit_low = "(c.attrs->'thresholds'->>'warn_low')::float8"
        limit_high = "(c.attrs->'thresholds'->>'warn_high')::float8"
        degraded = int(
            (
                await db.execute(
                    text(
                        f"SELECT count(DISTINCT (c.node_id, c.instance)) {_JOIN}{_LIVE}"
                        f"AND c.metric_key IN {OPTIC_METRICS} AND "
                        f"((c.attrs->'thresholds'->>'warn_low' IS NOT NULL "
                        f"  AND m.last_value < {limit_low}) "
                        f"OR (c.attrs->'thresholds'->>'warn_high' IS NOT NULL "
                        f"  AND m.last_value > {limit_high}))"
                    )
                )
            ).scalar_one()
        )
    return errors, degraded


async def poller_health(db: AsyncSession) -> dict[str, Any] | None:
    """The poller's own health (ADR-023) from its cycle records; None if it never ran."""
    row = (
        (
            await db.execute(
                text(
                    "SELECT at, nodes, items, samples, errors, duration_ms, lag_s, "
                    "EXTRACT(EPOCH FROM (now() - at)) AS age_s "
                    "FROM poller_cycle ORDER BY at DESC LIMIT 1"
                )
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return {**dict(row), "alive": row["age_s"] < 300}


async def alert_counts(db: AsyncSession) -> dict[str, int]:
    """Open alerts: unacknowledged by severity, and how many are acknowledged (M7)."""
    rows: dict[str, int] = dict(
        (
            await db.execute(
                text(
                    "SELECT severity, count(*) FROM alert WHERE state = 'active' GROUP BY severity"
                )
            )
        ).all()
    )
    acked = (
        await db.execute(text("SELECT count(*) FROM alert WHERE state = 'acknowledged'"))
    ).scalar_one()
    return {
        "critical": int(rows.get("critical", 0)),
        "warning": int(rows.get("warning", 0)),
        "info": int(rows.get("info", 0)),
        "acknowledged": int(acked),
    }


async def recent_events(db: AsyncSession, limit: int = 15) -> list[dict[str, Any]]:
    rows = await db.execute(
        select(Event, Node.sys_name, Node.mgmt_ip)
        .outerjoin(Node, Node.id == Event.node_id)
        .order_by(Event.at.desc(), Event.id.desc())
        .limit(limit)
    )
    return [
        {
            "at": e.at,
            "kind": e.kind,
            "severity": e.severity,
            "message": e.message,
            "node_id": e.node_id,
            "node": name or (str(ip) if ip else None),
        }
        for e, name, ip in rows.all()
    ]


# --- the zt-nms server itself (as seen from its container) ------------------------------------


@dataclass(frozen=True, slots=True)
class ServerInfo:
    cpu_percent: float | None
    ram_percent: float | None
    ram_used_mb: int | None
    ram_total_mb: int | None
    disk_percent: float | None
    disk_free_gb: float | None
    uptime_s: int | None
    app_uptime_s: int
    cpus: int
    scope: str  # "contenedor" when cgroup limits apply, else "servidor"


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="ascii") as fh:
            return fh.read()
    except OSError:
        return None


def _cpu_times() -> tuple[int, int] | None:
    line = (_read("/proc/stat") or "").split("\n", 1)[0].split()
    if len(line) < 5 or line[0] != "cpu":
        return None
    nums = [int(x) for x in line[1:]]
    idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
    return sum(nums), idle


def _meminfo() -> dict[str, int]:
    out: dict[str, int] = {}
    for line in (_read("/proc/meminfo") or "").split("\n"):
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            out[key] = int(parts[0])  # kB
    return out


def _cgroup_memory() -> tuple[int, int] | None:
    """(used, limit) bytes from cgroup v2 when the container has a memory limit."""
    limit = (_read("/sys/fs/cgroup/memory.max") or "max").strip()
    used = (_read("/sys/fs/cgroup/memory.current") or "").strip()
    if limit.isdigit() and used.isdigit() and int(limit) < 1 << 50:
        return int(used), int(limit)
    return None


async def server_info(sample_s: float = 0.25, disk_path: str = "/") -> ServerInfo:
    a = _cpu_times()
    await asyncio.sleep(sample_s)
    b = _cpu_times()
    cpu = None
    if a and b and b[0] > a[0]:
        cpu = round(100.0 * (1 - (b[1] - a[1]) / (b[0] - a[0])), 1)
    mem = _meminfo()
    cg = _cgroup_memory()
    if cg:
        used_kb, total_kb, scope = cg[0] // 1024, cg[1] // 1024, "contenedor"
    elif mem.get("MemTotal"):
        total_kb = mem["MemTotal"]
        used_kb = total_kb - mem.get("MemAvailable", mem.get("MemFree", 0))
        scope = "servidor"
    else:
        used_kb = total_kb = 0
        scope = "servidor"
    try:
        du = shutil.disk_usage(disk_path)
        disk_pct: float | None = round(100.0 * du.used / du.total, 1) if du.total else None
        disk_free: float | None = round(du.free / 1e9, 1)
    except OSError:
        disk_pct = disk_free = None
    up_raw = (_read("/proc/uptime") or "").split()
    return ServerInfo(
        cpu_percent=cpu,
        ram_percent=round(100.0 * used_kb / total_kb, 1) if total_kb else None,
        ram_used_mb=used_kb // 1024 if total_kb else None,
        ram_total_mb=total_kb // 1024 if total_kb else None,
        disk_percent=disk_pct,
        disk_free_gb=disk_free,
        uptime_s=int(float(up_raw[0])) if up_raw else None,
        app_uptime_s=int(time.time() - STARTED),
        cpus=os.cpu_count() or 1,
        scope=scope,
    )
