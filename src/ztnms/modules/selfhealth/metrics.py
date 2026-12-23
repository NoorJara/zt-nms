"""The system's own metrics (M9, ADR-042), read from what the processes already leave in the
database: no agent, no extra service, no Docker API. Each ``gather_*`` returns
``{metric_key: (value, unit)}``; keys are ``system.<subsystem>.<name>``.

Processes do not share memory (poller, worker and trapd are separate containers), so "stats of
objects in memory" are read from the tables those processes write: ``poller_cycle`` for the poller
and ``system_stat`` for the trap receiver.
"""

from __future__ import annotations

import json
import shutil
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import backups
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.logging import get_logger
from ztnms.core.models import AppSetting, AppUser, BackupRun, Node, SnmpCredential

log = get_logger("ztnms.selfhealth")
Metrics = dict[str, tuple[float, str | None]]
CYCLE_S = 60.0  # one poller scheduling cycle: lag is measured in these
WINDOW_MIN = 5  # poller averages look at this many minutes


def _f(value: Any) -> float:
    return float(value) if value is not None else 0.0


async def gather_poller(db: AsyncSession, settings: Settings) -> Metrics:
    """Poller: cycles/min, average cycle, nodes per cycle, timeouts, unreachable, lag."""
    row = (
        (
            await db.execute(
                text(
                    "SELECT count(*) AS cycles, avg(duration_ms) AS avg_ms, max(lag_s) AS max_lag, "
                    "(array_agg(nodes ORDER BY at DESC))[1] AS last_nodes, "
                    "EXTRACT(EPOCH FROM (now() - max(at))) AS age_s "
                    "FROM poller_cycle WHERE at > now() - make_interval(mins => :w)"
                ),
                {"w": WINDOW_MIN},
            )
        )
        .mappings()
        .one()
    )
    timeouts = (
        await db.execute(
            text(
                "SELECT count(DISTINCT c.node_id) FROM monitored_item m "
                "JOIN catalog_item c ON c.id = m.catalog_item_id "
                "WHERE m.enabled AND m.origin <> 'internal' "
                "AND m.last_error ILIKE 'tiempo de espera%' "
                "AND m.last_polled_at > now() - interval '2 minutes'"
            )
        )
    ).scalar_one()
    unreachable = (
        await db.execute(
            text("SELECT count(*) FROM node WHERE mon_status = 'down' AND origin <> 'internal'")
        )
    ).scalar_one()
    tasks = (
        await db.execute(
            text(
                "SELECT (SELECT count(*) FROM node_stage WHERE status = 'running') "
                "+ (SELECT count(*) FROM import_job WHERE status = 'running')"
            )
        )
    ).scalar_one()
    monitored = (
        await db.execute(
            text("SELECT count(*) FROM monitored_item WHERE enabled AND origin <> 'internal'")
        )
    ).scalar_one()
    alive = row["cycles"] > 0
    max_lag = _f(row["max_lag"])
    return {
        "system.poller.cycles_per_min": (round(row["cycles"] / WINDOW_MIN, 2), "1/min"),
        "system.poller.avg_cycle_ms": (round(_f(row["avg_ms"]), 1), "ms"),
        "system.poller.nodes_per_cycle": (_f(row["last_nodes"]), None),
        "system.poller.timeouts": (_f(timeouts), None),
        "system.poller.unreachable_nodes": (_f(unreachable), None),
        "system.poller.active_tasks": (_f(tasks), None),
        "system.poller.max_lag_s": (round(max_lag, 2), "s"),
        "system.poller.lag_cycles": (round(max_lag / CYCLE_S, 2), None),
        "system.poller.monitored_items": (_f(monitored), None),
        "system.poller.last_cycle_age_s": (round(_f(row["age_s"]) if alive else 9999.0, 1), "s"),
    }


async def gather_db(db: AsyncSession, settings: Settings) -> Metrics:
    """Database: sample inserts per minute, hypertable size, connections, slow queries."""
    inserted = (
        await db.execute(
            text("SELECT count(*) FROM sample WHERE time > now() - interval '1 minute'")
        )
    ).scalar_one()
    hyper = (
        await db.execute(
            text(
                "SELECT coalesce(sum(hypertable_size(format('%I.%I', hypertable_schema, "
                "hypertable_name)::regclass)), 0) FROM timescaledb_information.hypertables"
            )
        )
    ).scalar_one()
    conns, max_conns, slow = (
        await db.execute(
            text(
                "SELECT (SELECT count(*) FROM pg_stat_activity "
                " WHERE datname = current_database()), "
                "current_setting('max_connections')::int, "
                "(SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                " AND state = 'active' AND pid <> pg_backend_pid() "
                " AND now() - query_start > interval '1 second')"
            )
        )
    ).one()
    size = (await db.execute(text("SELECT pg_database_size(current_database())"))).scalar_one()
    # LISTEN/NOTIFY queue (the event bus): fraction of its 8 GB limit in use; a stalled listener
    # makes it grow until NOTIFY fails (ADR-042 addendum: this exception is now closed)
    notify = (await db.execute(text("SELECT pg_notification_queue_usage()"))).scalar_one()
    return {
        "system.db.notify_queue_pct": (round(100.0 * _f(notify), 2), "%"),
        "system.db.samples_per_min": (_f(inserted), "1/min"),
        "system.db.hypertable_bytes": (_f(hyper), "bytes"),
        "system.db.size_bytes": (_f(size), "bytes"),
        "system.db.connections": (_f(conns), None),
        "system.db.connections_pct": (round(100.0 * conns / max(max_conns, 1), 1), "%"),
        "system.db.slow_queries": (_f(slow), None),
    }


TRAPD_STALE_S = 60.0  # zt-trapd writes every 15 s: four missed beats
STARTUP_GRACE_S = 90.0  # after this process starts, a missing beat may just be the stack starting
_STARTED = time.monotonic()


async def gather_trapd(db: AsyncSession, settings: Settings) -> Metrics:
    """Trap receiver: per-minute rates from its own counter snapshots (``system_stat``), how long
    it has been silent, and how many nodes could send it traps (a trap-enabled SNMP profile)."""
    rows = (
        (
            await db.execute(
                text(
                    "SELECT data, EXTRACT(EPOCH FROM (now() - at)) AS age_s, "
                    "EXTRACT(EPOCH FROM now()) AS now_s FROM system_stat "
                    "WHERE source = 'trapd' AND at > now() - interval '15 minutes' "
                    "ORDER BY at DESC LIMIT 21"  # five minutes of beats
                )
            )
        )
        .mappings()
        .all()
    )
    starting = time.monotonic() - _STARTED < STARTUP_GRACE_S and (
        not rows or float(rows[0]["age_s"]) > TRAPD_STALE_S
    )
    # the same resolution the receiver uses to accept a trap; its socket is IPv4 only
    expected = (
        await db.execute(
            select(func.count())
            .select_from(Node)
            .join(SnmpCredential, SnmpCredential.id == inv.applied_credential_id())
            .where(
                SnmpCredential.use_for_traps.is_(True),
                SnmpCredential.version == "v2c",
                Node.origin != "internal",
                func.family(Node.mgmt_ip) == 4,
            )
        )
    ).scalar_one()
    out: Metrics = {"system.trapd.expected_sources": (_f(expected), None)}
    if not rows:  # no snapshot lately: the receiver is not running (or is not enabled)
        out.update(
            {
                "system.trapd.stats_age_s": (9999.0, "s"),
                "system.trapd.listening": (-1.0, None),  # -1: not known
                "system.trapd.stalled_s": (0.0, "s"),
                "system.trapd.failing": (0.0, None),
                "system.trapd.dropped_per_min": (0.0, "1/min"),
                "system.trapd.starting": (float(starting), None),
                "system.trapd.received_per_min": (0.0, "1/min"),
                "system.trapd.uncorrelated_per_min": (0.0, "1/min"),
                "system.trapd.deduplicated_per_min": (0.0, "1/min"),
                "system.trapd.silent_s": (9999.0, "s"),
            }
        )
        return out
    latest = rows[0]["data"]
    # the same process (same start time) -> counters grow: take the oldest snapshot of the window
    same = [r for r in rows if r["data"].get("started_at") == latest.get("started_at")]
    oldest = same[-1]
    minutes = max((float(oldest["age_s"]) - float(rows[0]["age_s"])) / 60.0, 0.0)

    def rate(key: str) -> float:
        if len(same) < 2 or minutes <= 0:
            return 0.0
        return float(round(max(latest.get(key, 0) - oldest["data"].get(key, 0), 0) / minutes, 2))

    last_trap = latest.get("last_trap_at") or latest.get("started_at") or float(rows[0]["now_s"])
    out.update(
        {
            "system.trapd.stats_age_s": (round(float(rows[0]["age_s"]), 1), "s"),
            "system.trapd.listening": (float(latest.get("listening", -1)), None),
            "system.trapd.stalled_s": (float(latest.get("stalled_s", 0)), "s"),
            "system.trapd.failing": (float(latest.get("failing", 0)), None),
            "system.trapd.dropped_per_min": (rate("queue_dropped"), "1/min"),
            "system.trapd.starting": (float(starting), None),
            "system.trapd.received_per_min": (rate("received"), "1/min"),
            "system.trapd.uncorrelated_per_min": (rate("unknown_source"), "1/min"),
            "system.trapd.deduplicated_per_min": (rate("duplicates"), "1/min"),
            "system.trapd.silent_s": (
                round(max(float(rows[0]["now_s"]) - float(last_trap), 0.0), 1),
                "s",
            ),
        }
    )
    return out


async def gather_discovery(db: AsyncSession, settings: Settings) -> Metrics:
    """Discovery: nodes waiting for it, nodes being discovered now, when the last one finished."""
    pending, running = (
        await db.execute(
            text(
                "SELECT count(DISTINCT s.node_id) FILTER (WHERE s.status = 'pending'), "
                "count(DISTINCT s.node_id) FILTER (WHERE s.status = 'running') "
                "FROM node_stage s JOIN node n ON n.id = s.node_id WHERE n.origin <> 'internal'"
            )
        )
    ).one()
    last = (
        await db.execute(
            text(
                "SELECT EXTRACT(EPOCH FROM max(last_discovery_at)), "
                "EXTRACT(EPOCH FROM (now() - max(last_discovery_at))) "
                "FROM node WHERE origin <> 'internal'"
            )
        )
    ).one()
    return {
        "system.discovery.pending": (_f(pending), None),
        "system.discovery.running": (_f(running), None),
        # epoch seconds of the last completed discovery (0 = none yet) and how long ago it was
        "system.discovery.last_completed_ts": (_f(last[0]), "s"),
        "system.discovery.last_completed_age_s": (
            round(_f(last[1]), 1) if last[0] else 9999.0,
            "s",
        ),
    }


def disk_usage() -> tuple[int, int]:
    """(total, free) bytes of the filesystem this process runs on. In a container that is the disk
    of Docker's data directory, where the database volume normally lives too."""
    usage = shutil.disk_usage("/")
    return usage.total, usage.free


# The policy jobs that must exist: (procedure, hypertable or aggregate, needs the alerting module).
EXPECTED_JOBS = (
    ("policy_retention", "sample", False),
    ("policy_compression", "sample", False),
    ("policy_retention", "sample_status", False),
    ("policy_retention", "sample_1h", False),
    ("policy_refresh_continuous_aggregate", "sample_1h", False),
    ("policy_retention", "alert_event", True),
)
# just past health.POLICY_IDLE_H (48 h): what a reference that cannot be right is worth
SUSPECT_REF_AGE = timedelta(hours=49)
JOB_SEEN_KEY = "selfhealth.job_first_seen"  # {job id: when this check first saw it}


async def _retention_lag_d(db: AsyncSession, settings: Settings) -> float:
    """Days the oldest expired chunk of any of our hypertables has outlived its retention."""
    alerting = "alerting" in settings.module_names
    rows = (
        await db.execute(
            text(
                "WITH targets(sch, name, days) AS ("
                " SELECT current_schema(), 'sample', CAST(:raw AS int)"
                " UNION ALL SELECT current_schema(), 'sample_status', CAST(:raw AS int)"
                " UNION ALL SELECT current_schema(), 'alert_event', CAST(:alert AS int)"
                " WHERE CAST(:alerting AS bool)"
                " UNION ALL SELECT materialization_hypertable_schema, "
                "   materialization_hypertable_name, CAST(:hourly AS int)"
                "   FROM timescaledb_information.continuous_aggregates"
                "   WHERE view_schema = current_schema() AND view_name = 'sample_1h') "
                "SELECT coalesce(max(greatest(extract(epoch FROM now() - "
                " (c.range_end + t.days * interval '1 day')) / 86400, 0)), 0) "
                "FROM timescaledb_information.chunks c JOIN targets t "
                " ON c.hypertable_schema = t.sch AND c.hypertable_name = t.name"
            ),
            {
                "raw": settings.retention_raw_days,
                "alert": settings.alert_retention_days,
                "hourly": settings.retention_1h_days,
                "alerting": alerting,
            },
        )
    ).scalar_one()
    return _f(rows)


def _first_seen(value: object, now: datetime) -> datetime | None:
    """A stored first-seen time, or None if it cannot be right: not a date, no zone, or later than
    now (the role of the services can write it, and a date in the future would hide a stopped
    job)."""
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when if when.tzinfo is not None and when <= now else None


REFRESH_PROC = "policy_refresh_continuous_aggregate"


async def _refresh_windows_altered(db: AsyncSession, job_ids: list[int]) -> int:
    """How many of the refresh jobs no longer cover the window migration 0012 gave them (3 days
    back, 1 hour short of now). Apart from the rest of the reading: a setting that cannot even be
    read as an interval counts as altered, and does not take the other numbers with it."""
    altered = 0
    for job_id in job_ids:
        try:
            async with db.begin_nested():
                same = (
                    await db.execute(
                        text(
                            "SELECT CAST(CAST(config ->> 'start_offset' AS interval) AS text) = "
                            "CAST(INTERVAL '3 days' AS text) AND "
                            "CAST(CAST(config ->> 'end_offset' AS interval) AS text) = "
                            "CAST(INTERVAL '1 hour' AS text) FROM timescaledb_information.jobs "
                            "WHERE job_id = :j"
                        ),
                        {"j": job_id},
                    )
                ).scalar_one_or_none()
        except DBAPIError as exc:
            # only "this is not an interval" (class 22) says the window is altered; any other
            # failure (permissions, a cancelled query...) is a reading that failed: it goes up
            if str(getattr(exc.orig, "sqlstate", "") or "")[:2] != "22":
                raise
            same = False
        altered += 0 if same else 1
    return altered


async def _policy_jobs(db: AsyncSession, settings: Settings) -> tuple[float, int, int]:
    """(hours since the policy job that has gone longest without a finished run, number of the
    expected jobs that do not exist, number of them paused or, for the refresh, with another
    window than migration 0012 gave it: the operator's choice is respected, only told). A job
    that has never finished a run is counted from the first time this check saw it: every job
    has its own reference, so recreating one policy does not give another a fresh start."""
    names = sorted({name for _proc, name, _alerting in EXPECTED_JOBS})
    rows = (
        await db.execute(
            text(
                "SELECT j.job_id, j.proc_name, j.hypertable_name, "
                # a job that started but never finished has -infinity: that is "never"
                " CASE WHEN isfinite(s.last_successful_finish) THEN s.last_successful_finish END, "
                " NOT j.scheduled "
                "FROM timescaledb_information.jobs j "
                "LEFT JOIN timescaledb_information.job_stats s ON s.job_id = j.job_id "
                "WHERE j.proc_name = ANY(CAST(:procs AS text[])) AND j.hypertable_schema = "
                " current_schema() AND j.hypertable_name = ANY(CAST(:names AS text[]))"
            ),
            {"procs": sorted({proc for proc, _n, _a in EXPECTED_JOBS}), "names": names},
        )
    ).all()
    alerting = "alerting" in settings.module_names
    expected = {
        (proc, name)
        for proc, name, needs_alerting in EXPECTED_JOBS
        if alerting or not needs_alerting
    }
    # a job of a module that is switched off (left over from before) is nobody's business
    rows = [r for r in rows if (r[1], r[2]) in expected]
    present = {(proc, name) for _id, proc, name, _ok, _alt in rows}
    missing = len(expected - present)
    altered = sum(1 for r in rows if r[4])
    altered += await _refresh_windows_altered(
        db, [r[0] for r in rows if r[1] == REFRESH_PROC and not r[4]]
    )
    now = datetime.now(UTC)
    stored = (
        await db.execute(select(AppSetting.value).where(AppSetting.key == JOB_SEEN_KEY))
    ).scalar_one_or_none()
    seen: dict[str, str] = dict(stored) if isinstance(stored, dict) else {}
    ids = {str(r[0]) for r in rows}
    updated = {k: v for k, v in seen.items() if k in ids}  # forget the jobs that are gone
    for key in list(updated):
        if _first_seen(updated[key], now) is None:
            # unreadable or in the future: somebody (or a clock) touched it. Starting again from
            # now would let repeated rewrites keep a stopped job at zero hours forever, so it is
            # treated as old enough to be a problem; a finished run (real evidence) clears it.
            updated[key] = (now - SUSPECT_REF_AGE).isoformat()
    idle = 0.0
    for job_id, _proc, _name, finished, _alt in rows:
        key = str(job_id)
        if finished is not None:
            since = finished
        else:
            if key not in updated:
                updated[key] = now.isoformat()
            since = _first_seen(updated[key], now) or now
        idle = max(idle, (now - since).total_seconds() / 3600)
    if updated != seen:
        await db.execute(
            text(
                "INSERT INTO app_setting (key, value, description) "
                "VALUES (:k, CAST(:v AS jsonb), 'Primera vez que Salud vio cada trabajo') "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"
            ),
            {"k": JOB_SEEN_KEY, "v": json.dumps(updated)},
        )
    return max(idle, 0.0), missing, altered


async def gather_retention(db: AsyncSession, settings: Settings) -> Metrics:
    """Is the automatic purge working? From TimescaleDB's own catalog:
    ``retention_lag_d``: days past its retention that the oldest expired chunk has been kept (a
    healthy daily purge leaves at most one); ``policy_idle_h``: hours since the policy job that
    has gone longest without finishing a run; ``policy_missing``: expected policy jobs that do
    not exist. ``retention_readable`` is 1 only when both readings worked: a reading that fails
    is told (log and metric), never taken as "all is well"."""
    out: Metrics = {}
    readable = True
    try:
        async with db.begin_nested():
            out["system.storage.retention_lag_d"] = (
                round(await _retention_lag_d(db, settings), 6),
                "d",
            )
    except Exception as exc:
        readable = False
        log.warning("retention_lag_unreadable", error=type(exc).__name__)
    try:
        async with db.begin_nested():
            idle, missing, altered = await _policy_jobs(db, settings)
        out["system.storage.policy_idle_h"] = (round(idle, 6), "h")
        out["system.storage.policy_missing"] = (float(missing), None)
        out["system.storage.policy_altered"] = (float(altered), None)
    except Exception as exc:
        readable = False
        log.warning("retention_jobs_unreadable", error=type(exc).__name__)
    out["system.storage.retention_readable"] = (float(readable), None)
    return out


async def gather_storage(db: AsyncSession, settings: Settings) -> Metrics:
    """Free disk and the state of the backups. ``backup_service``: -1 it never reported (no
    backup service here), 0 it stopped reporting, 1 alive. ``backup_age_h``: -1 no good one yet."""
    total, free = disk_usage()
    out: Metrics = {
        "system.storage.disk_free_pct": (round(100.0 * free / max(total, 1), 1), "%"),
        "system.storage.disk_free_bytes": (float(free), "bytes"),
    }
    state = await backups.status(db)
    last = (
        await db.execute(
            select(BackupRun.status)
            .where(BackupRun.status.in_(("ok", "error")))
            .order_by(BackupRun.finished_at.desc().nulls_last(), BackupRun.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    age = -1.0
    if state.last_ok is not None and state.last_ok.finished_at is not None:
        age = (datetime.now(UTC) - state.last_ok.finished_at).total_seconds() / 3600
    alive = -1.0 if state.heartbeat_at is None else float(state.service_alive)
    first_user = (await db.execute(select(func.min(AppUser.created_at)))).scalar_one_or_none()
    installed = (
        (datetime.now(UTC) - first_user).total_seconds() / 3600 if first_user is not None else 0.0
    )
    out.update(
        {
            "system.storage.backup_service": (alive, None),
            "system.storage.backup_age_h": (round(age, 1), "h"),
            "system.storage.backup_failed": (float(last == "error"), None),
            "system.storage.backup_unwritable": (float(state.writable is False), None),
            "system.storage.backup_disk_free_pct": (
                float(state.free_pct) if state.free_pct is not None else 100.0,
                "%",
            ),
            "system.storage.installed_h": (round(installed, 1), "h"),
            "system.storage.backup_required": (float(settings.env == "prod"), None),
        }
    )
    out.update(await gather_retention(db, settings))
    return out


GATHERERS = (gather_poller, gather_db, gather_trapd, gather_discovery, gather_storage)


async def gather_all(db: AsyncSession, settings: Settings) -> Metrics:
    out: Metrics = {}
    for gather in GATHERERS:
        out.update(await gather(db, settings))
    return out
