"""The system's own metrics (M9, ADR-042), read from what the processes already leave in the
database: no agent, no extra service, no Docker API. Each ``gather_*`` returns
``{metric_key: (value, unit)}``; keys are ``system.<subsystem>.<name>``.

Processes do not share memory (poller, worker and trapd are separate containers), so "stats of
objects in memory" are read from the tables those processes write: ``poller_cycle`` for the poller
and ``system_stat`` for the trap receiver.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.config import Settings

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
    return {
        "system.db.samples_per_min": (_f(inserted), "1/min"),
        "system.db.hypertable_bytes": (_f(hyper), "bytes"),
        "system.db.size_bytes": (_f(size), "bytes"),
        "system.db.connections": (_f(conns), None),
        "system.db.connections_pct": (round(100.0 * conns / max(max_conns, 1), 1), "%"),
        "system.db.slow_queries": (_f(slow), None),
    }


GATHERERS = (gather_poller, gather_db)


async def gather_all(db: AsyncSession, settings: Settings) -> Metrics:
    out: Metrics = {}
    for gather in GATHERERS:
        out.update(await gather(db, settings))
    return out
