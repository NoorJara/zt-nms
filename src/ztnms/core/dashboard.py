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
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import alert_closure, alert_query, node_interfaces
from ztnms.core.events import event_ident
from ztnms.core.models import Event, Node, NodeComponent, Site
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


# --- the table of the home page: open failures or recent activity --------------------------------

HOME_VIEWS = {"abiertas": "Fallas abiertas", "actividad": "Actividad reciente"}
HOME_ROWS = 5
# the stored kinds that are something that HAPPENED (labels, rejected traps and repeats are not)
ALERT_ACTIVITY = (
    "opened", "resolved", "acked", "escalated", "de-escalated", "loop_state", "loop_reopened",
    "trap",
)  # fmt: skip
ALERT_ACTIVITY_LABELS = {
    "opened": "Falla abierta",
    "acked": "Reconocimiento",
    "escalated": "Cambio de severidad",
    "de-escalated": "Cambio de severidad",
    "loop_state": "Cambio en loop L2",
    "loop_reopened": "Loop L2 reabierto",
    "trap": "Trap",
}
EVENT_LABELS = {
    "node_added": "Alta de nodo",
    "node_updated": "Cambio de nodo",
    "discovery": "Discovery",
    "discovery.change": "Cambio detectado",
    "status": "Cambio de estado",
    "lldp": "Vecinos LLDP",
}


async def open_failures(
    db: AsyncSession, *, site_id: int | None = None, now: datetime | None = None
) -> dict[str, Any]:
    """The first open alarms of the scope, however old, and the totals of the whole scope."""
    flt = alert_query.AlertFilter(view="abiertas", site_id=site_id)
    return await alert_query.search(db, flt, now=now, limit=HOME_ROWS)


def _activity_label(kind: str, payload: dict[str, Any]) -> str:
    if kind == "resolved":  # the stored reason says what the closing is allowed to claim
        return alert_closure.label(payload.get("reason"), payload.get("by"))
    return ALERT_ACTIVITY_LABELS.get(kind, kind)


async def recent_activity(
    db: AsyncSession,
    *,
    site_id: int | None = None,
    alerts: bool = True,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """The last things that happened in the scope, each named by its real stored type. Alarm
    history and traps need the alarm permission (``alerts``); inventory events do not."""
    now = now or datetime.now(UTC)
    items: list[dict[str, Any]] = []
    if alerts:
        found = await db.execute(
            text(
                "SELECT e.id, e.time, e.kind, e.message, e.payload, e.alert_id, "
                "coalesce(e.node_id, a.node_id) AS node_id, a.severity AS alert_severity, "
                "a.state, a.acked_by, a.resolved_by "
                "FROM alert_event e LEFT JOIN alert a ON a.id = e.alert_id "
                "LEFT JOIN node n ON n.id = coalesce(e.node_id, a.node_id) "
                "WHERE e.kind = ANY(:kinds) AND (CAST(:site AS integer) IS NULL "
                "OR n.site_id = :site OR a.dedup_key LIKE :loop) "
                "ORDER BY e.time DESC, e.id DESC LIMIT :limit"
            ),
            {
                "kinds": list(ALERT_ACTIVITY), "site": site_id,
                "loop": f"trap:loop:{site_id}:%", "limit": HOME_ROWS,
            },
        )  # fmt: skip
        for e in found.mappings():
            if e["kind"] == "trap" and e["alert_id"] is None:
                query = urlencode({"id": e["id"], "at": e["time"].isoformat()})
                href = f"/m/alerting/traps/event?{query}"
            elif e["alert_id"] is not None:
                href = f"/m/alerting/alert/{e['alert_id']}"
            else:
                href = "/m/alerting/traps"
            has_alert = e["state"] is not None
            who = e["acked_by"]
            if e["state"] == "resolved":
                who = None if e["resolved_by"] == "auto" else e["resolved_by"]
            items.append(
                {
                    "at": e["time"],
                    "type": _activity_label(e["kind"], e["payload"] or {}),
                    "kind": e["kind"],
                    "what": e["message"],
                    "href": href,
                    "node_id": e["node_id"],
                    "alert_id": e["alert_id"] if has_alert else None,
                    "severity": e["alert_severity"] if has_alert else None,
                    "attention": alert_query.ATTENTION.get(e["state"]) if has_alert else None,
                    "responsible": who,
                    "ident": None,
                }
            )
    scoped = select(Event, Node).outerjoin(Node, Node.id == Event.node_id)
    if site_id:
        scoped = scoped.where(Node.site_id == site_id)
    rows = await db.execute(scoped.order_by(Event.at.desc(), Event.id.desc()).limit(HOME_ROWS))
    for event, node in rows.all():
        recovered = (
            event.kind == "status"
            and (event.data or {}).get("to") == "up"
            and (event.data or {}).get("from") in ("down", "warning")
        )
        items.append(
            {
                "at": event.at,
                "type": "Recuperación" if recovered else EVENT_LABELS.get(event.kind, event.kind),
                "kind": event.kind,
                "what": tidy_message(event.message, _event_name(event, node)),
                "href": f"/events/{event.id}",
                "node_id": event.node_id,
                "alert_id": None,
                "severity": None,
                "attention": None,
                "responsible": None,
                "ident": event_ident(event, node),
            }
        )
    items.sort(key=lambda i: i["at"], reverse=True)
    items = items[:HOME_ROWS]
    wanted = {i["node_id"] for i in items if i["node_id"]}
    places: dict[int, tuple[Node, str | None]] = {}
    if wanted:
        found_nodes = await db.execute(
            select(Node, Site.name)
            .outerjoin(Site, Site.id == Node.site_id)
            .where(Node.id.in_(wanted))
        )
        places = {n.id: (n, name) for n, name in found_nodes.all()}
    for item in items:
        found_node = places.get(item["node_id"])
        live = found_node[0] if found_node else None
        ident = item.pop("ident") or {}
        item["node_name"] = ident.get("name") or (live.shown_name if live else None)
        item["node_ip"] = ident.get("ip") or (str(live.mgmt_ip) if live else None)
        item["has_node"] = live is not None
        # the name of the event's moment; the screen says when it is today's, or what it is now
        item["name_note"] = "nombre actual" if ident.get("name_is_current") else None
        item["current_name"] = ident.get("current_name")
        item["site"] = found_node[1] if found_node else None
        item["age_s"] = max(0, int((now - item["at"]).total_seconds()))
    return items
