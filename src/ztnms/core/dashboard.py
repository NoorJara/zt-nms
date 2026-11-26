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

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import alert_query, node_interfaces
from ztnms.core.events import event_ident
from ztnms.core.models import Event, Node, NodeComponent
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
ATTENTION = alert_query.ATTENTION
FAILURE_VIEWS = {
    "recientes": "Abiertas y resueltas en 24 h",
    "abiertas": "Solo abiertas (pendientes y reconocidas)",
    "pendientes": "Pendientes",
    "reconocidas": "Reconocidas",
    "resueltas": "Resueltas en 7 días",
}
MAX_FAILURES = 50


async def failures(
    db: AsyncSession,
    *,
    view: str = "recientes",
    site_id: int | None = None,
    node_id: int | None = None,
    alert_id: int | None = None,
    family: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Open and recently resolved alerts for the home page, with the counts of each state."""
    view = view if view in FAILURE_VIEWS else "recientes"
    flt = alert_query.AlertFilter(
        view=view, site_id=site_id, node_id=node_id, alert_id=alert_id, family=family
    )
    data = await alert_query.search(db, flt, now=now, limit=MAX_FAILURES)
    return {**data, "view": view}


HISTORY_PER_ALERT = 12
LOOSE_EVENTS = 8


def _evidence_ids(detail: dict[str, Any]) -> list[int]:
    """The trap events an alarm says it was built from (trap rules and M17 keep their ids)."""
    found: list[int] = []
    for key in ("events", "evidence"):
        values = detail.get(key)
        if isinstance(values, list):
            found += [v for v in values if isinstance(v, int)]
    return found[-HISTORY_PER_ALERT:]


async def activity(
    db: AsyncSession,
    rows: list[dict[str, Any]],
    *,
    site_id: int | None = None,
    node_id: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """What happened around the listed alarms. An event belongs to an alarm ONLY when stored data
    says so (it carries the alarm's id, or the alarm names it as evidence); everything else is
    listed apart, including traps that opened nothing."""
    now = now or datetime.now(UTC)
    ids = [r["id"] for r in rows]
    history: dict[int, list[dict[str, Any]]] = {i: [] for i in ids}
    if ids:
        found = await db.execute(
            text(
                "SELECT id, alert_id, time, kind, message, author FROM alert_event "
                "WHERE alert_id = ANY(:ids) ORDER BY time DESC, id DESC LIMIT 600"
            ),
            {"ids": ids},
        )
        for e in found.mappings():
            bucket = history[e["alert_id"]]
            if len(bucket) < HISTORY_PER_ALERT:
                bucket.append(dict(e))
    wanted = {r["id"]: _evidence_ids(r["detail"]) for r in rows}
    every = sorted({i for values in wanted.values() for i in values})
    traps: dict[int, dict[str, Any]] = {}
    if every:
        found = await db.execute(
            text(
                "SELECT id, time, message FROM alert_event WHERE id = ANY(:ids) AND kind = 'trap'"
            ),
            {"ids": every},
        )
        traps = {e["id"]: dict(e) for e in found.mappings()}
    loose = await db.execute(
        text(
            "SELECT e.id, e.time, e.message, e.node_id FROM alert_event e "
            "LEFT JOIN node n ON n.id = e.node_id "
            "WHERE e.kind = 'trap' AND e.alert_id IS NULL AND e.time >= :since "
            "AND NOT (e.id = ANY(:used)) "
            "AND (CAST(:site AS integer) IS NULL OR n.site_id = :site) "
            "AND (CAST(:node AS integer) IS NULL OR e.node_id = :node) "
            "AND NOT EXISTS (SELECT 1 FROM alert a WHERE a.detail->'events' @> to_jsonb(e.id) "
            "                OR a.detail->'evidence' @> to_jsonb(e.id)) "
            "ORDER BY e.time DESC, e.id DESC LIMIT :limit"
        ),
        {
            "since": now - timedelta(hours=24), "used": every, "site": site_id, "node": node_id,
            "limit": LOOSE_EVENTS,
        },
    )  # fmt: skip
    scoped = select(Event, Node).outerjoin(Node, Node.id == Event.node_id)
    if site_id:
        scoped = scoped.where(Node.site_id == site_id)
    if node_id:
        scoped = scoped.where(Event.node_id == node_id)
    operational = await db.execute(
        scoped.order_by(Event.at.desc(), Event.id.desc()).limit(LOOSE_EVENTS)
    )
    return {
        "history": history,
        "evidence": {
            alarm: [traps[i] for i in values if i in traps] for alarm, values in wanted.items()
        },
        "loose_traps": [dict(e) for e in loose.mappings()],
        "events": [
            {
                "id": e.id,
                "at": e.at,
                "kind": e.kind,
                "severity": e.severity,
                "message": tidy_message(e.message, _event_name(e, node)),
                "ident": event_ident(e, node),
            }
            for e, node in operational.all()
        ],
    }
