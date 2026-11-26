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
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import node_interfaces
from ztnms.core.events import event_ident
from ztnms.core.models import Alert, Event, Node, NodeComponent, Site
from ztnms.core.names import tidy_message

STATUSES = ("up", "down", "warning", "unmonitored")
STARTED = time.time()


async def node_counts(db: AsyncSession) -> dict[str, int]:
    rows = dict(
        (
            await db.execute(
                select(Node.mon_status, func.count())
                .where(Node.origin != "internal")
                .group_by(Node.mon_status)
            )
        ).all()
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
    """From the poller's last readings: UNIQUE interfaces with an error/discard rate above zero, and
    UNIQUE interfaces whose optic is outside its own (discovered) warning limits (Rx and Tx of one
    interface count once). The same definition as the tables behind the counters
    (``node_interfaces``). None when nothing is being polled: "sin datos", not an invented zero."""
    seen = (
        await db.execute(
            text(
                f"SELECT count(*) FILTER (WHERE c.metric_key IN {ERROR_METRICS}), "
                f"count(*) FILTER (WHERE c.metric_key IN {OPTIC_METRICS}) {_JOIN}{_LIVE}"
            )
        )
    ).one()
    errors, optics = await node_interfaces.bad_pairs(db)
    return (len(errors) if seen[0] else None, len(optics) if seen[1] else None)


async def poller_health(db: AsyncSession) -> dict[str, Any] | None:
    """Use the periodic load reports for liveness and cycle records for completed work."""
    load = (
        (
            await db.execute(
                text(
                    "SELECT count(*) AS reporting, "
                    "COALESCE(sum((value->>'snmp_active')::int + (value->>'cli_active')::int "
                    "+ (value->>'snmp_waiting')::int + (value->>'cli_waiting')::int), 0) AS jobs "
                    "FROM app_setting WHERE key LIKE 'poller.load.%' "
                    "AND updated_at > now() - interval '5 minutes'"
                )
            )
        )
        .mappings()
        .one()
    )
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
    if row is None and not load["reporting"]:
        return None
    return {
        "cycle": dict(row) if row is not None else None,
        "reporting": bool(load["reporting"]),
        "jobs": int(load["jobs"]),
    }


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


def _event_name(event: Event, node: Node | None) -> str | None:
    if node is not None:
        return node.label
    ref = (event.data or {}).get("node")
    if isinstance(ref, dict):
        return str(ref.get("name") or ref.get("ip") or "") or None
    return None


async def recent_events(db: AsyncSession, limit: int = 15) -> list[dict[str, Any]]:
    rows = await db.execute(
        select(Event, Node)
        .outerjoin(Node, Node.id == Event.node_id)
        .order_by(Event.at.desc(), Event.id.desc())
        .limit(limit)
    )
    return [
        {
            "id": e.id,
            "at": e.at,
            "kind": e.kind,
            "severity": e.severity,
            "message": tidy_message(e.message, _event_name(e, node)),
            "node_id": e.node_id,
            "node": node.label if node is not None else None,
            "ident": event_ident(e, node),
        }
        for e, node in rows.all()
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


# --- failures shown on the home page ------------------------------------------------------------

# the only attention states zt-nms stores (Alert.state); there is no «taken» nor «in review»
ATTENTION = {"active": "Pendiente", "acknowledged": "Reconocida", "resolved": "Resuelta"}
FAILURE_VIEWS = {
    "recientes": "Abiertas y resueltas en 24 h",
    "abiertas": "Solo abiertas (pendientes y reconocidas)",
    "pendientes": "Pendientes",
    "reconocidas": "Reconocidas",
    "resueltas": "Resueltas en 7 días",
}
RECENT_RESOLVED = timedelta(hours=24)
HISTORY = timedelta(days=7)
MAX_FAILURES = 50


def _in_site(site_id: int) -> Any:
    # a loop incident has no node: its dedup key carries the site
    return or_(Node.site_id == site_id, Alert.dedup_key.like(f"trap:loop:{site_id}:%"))


async def failures(
    db: AsyncSession,
    *,
    view: str = "recientes",
    site_id: int | None = None,
    node_id: int | None = None,
    alert_id: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Open and recently resolved alerts for the home page, with the counts of each state.

    Pending ones first, then by severity, newest first. ``responsible`` is who acknowledged or
    resolved it, only when stored."""
    now = now or datetime.now(UTC)
    view = view if view in FAILURE_VIEWS else "recientes"
    recent = and_(Alert.state == "resolved", Alert.resolved_at >= now - RECENT_RESOLVED)
    week = and_(Alert.state == "resolved", Alert.resolved_at >= now - HISTORY)
    where = {
        "recientes": or_(Alert.state != "resolved", recent),
        "abiertas": Alert.state != "resolved",
        "resueltas_24h": recent,
        "pendientes": Alert.state == "active",
        "reconocidas": Alert.state == "acknowledged",
        "resueltas": week,
    }

    def scoped(stmt: Any) -> Any:
        stmt = stmt.outerjoin(Node, Node.id == Alert.node_id)
        if alert_id:
            return stmt.where(Alert.id == alert_id)
        if node_id:
            stmt = stmt.where(Alert.node_id == node_id)
        return stmt.where(_in_site(site_id)) if site_id else stmt

    counts = {}
    for key, condition in where.items():
        stmt = scoped(select(func.count()).select_from(Alert)).where(condition)
        counts[key] = int((await db.execute(stmt)).scalar_one())
    severity_rows = (
        await db.execute(
            scoped(select(Alert.severity, func.count()).select_from(Alert))
            .where(where["abiertas"])
            .group_by(Alert.severity)
        )
    ).all()
    oldest = (
        await db.execute(
            scoped(select(func.min(Alert.opened_at)).select_from(Alert)).where(where["abiertas"])
        )
    ).scalar_one()
    # a selected failure is listed whatever its state or age; the counts stay truthful
    listed = Alert.id == alert_id if alert_id else where[view]
    order = (
        case((Alert.state == "active", 0), (Alert.state == "acknowledged", 1), else_=2),
        case((Alert.severity == "critical", 0), (Alert.severity == "warning", 1), else_=2),
        Alert.opened_at.desc(),
        Alert.id.desc(),
    )
    rows = (
        await db.execute(
            scoped(select(Alert, Node)).where(listed).order_by(*order).limit(MAX_FAILURES)
        )
    ).all()
    sites = {s.id: s for s in (await db.execute(select(Site))).scalars()}
    out = []
    for alert, node in rows:
        loop_site = alert.detail.get("site_id") if alert.node_id is None else None
        site = sites.get(node.site_id if node is not None else int(loop_site or 0))
        resolver = alert.resolved_by
        if alert.state == "resolved":
            who = "automática" if resolver == "auto" else resolver
        else:
            who = alert.acked_by
        out.append(
            {
                "id": alert.id,
                "title": alert.title,
                "severity": alert.severity,
                "state": alert.state,
                "attention": ATTENTION.get(alert.state, alert.state),
                "responsible": who,
                "acked_by": alert.acked_by,
                "since": alert.opened_at,
                "age_s": max(0, int((now - alert.opened_at).total_seconds())),
                "resolved_at": alert.resolved_at,
                "node_id": node.id if node is not None else None,
                "node_name": node.shown_name if node is not None else None,
                "node_ip": str(node.mgmt_ip) if node is not None else None,
                "site": site.name if site is not None else None,
            }
        )
    return {
        "view": view,
        "rows": out,
        "counts": counts,
        "total": len(out) if alert_id else counts[view],
        "open_by_severity": {str(k): int(v) for k, v in severity_rows},
        "oldest_open": oldest,
    }
