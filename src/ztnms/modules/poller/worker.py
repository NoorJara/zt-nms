"""The ``poller`` worker (process role ``poller``): a tick loop that starts one job per node with
due items, bounded per node and globally, and records its own health every minute (ADR-023)."""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import series
from ztnms.core.config import Settings
from ztnms.core.logging import get_logger
from ztnms.core.models import PollerCycle
from ztnms.core.modules import WorkerContext
from ztnms.modules.poller.runner import (
    Baselines,
    JobResult,
    NodeJob,
    Reader,
    plan,
    run_job,
    snmp_reader,
)

log = get_logger("ztnms.poller")
TICK_S = 2.0
STATS_EVERY_S = 60.0
KEEP_CYCLES_DAYS = 7


class Poller:
    """State of one poller shard. ``tick`` is separate from the loop so tests can drive it."""

    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        reader: Reader = snmp_reader,
    ) -> None:
        self.factory = factory
        self.settings = settings
        self.reader = reader
        self.baselines = Baselines()
        self.running: dict[int, int] = {}  # node_id -> jobs in flight
        self.tasks: set[asyncio.Task[None]] = set()
        self.inflight = asyncio.Semaphore(settings.poller_max_inflight)
        self._acc = {"nodes": 0, "items": 0, "samples": 0, "errors": 0, "ms": 0, "lag": 0.0}
        self._since = time.monotonic()

    async def _one(self, job: NodeJob) -> None:
        try:
            async with self.inflight:
                res = await run_job(self.factory, job, self.reader, self.baselines)
            self._record(job, res)
        except Exception as exc:  # one broken node must never stop the poller
            log.warning("poll_job_failed", node_id=job.node_id, error=type(exc).__name__)
            self._acc["errors"] += len(job.items)
        finally:
            left = self.running.get(job.node_id, 1) - 1
            if left <= 0:
                self.running.pop(job.node_id, None)
            else:
                self.running[job.node_id] = left

    def _record(self, job: NodeJob, res: JobResult) -> None:
        a = self._acc
        a["nodes"] += 1
        a["items"] += len(job.items)
        a["samples"] += len(res.numeric) + len(res.states)
        a["errors"] += res.errors
        a["ms"] += res.duration_ms
        a["lag"] = max(a["lag"], res.lag_s)

    async def tick(self) -> int:
        """Plan and start the jobs that are due. Returns how many were started."""
        async with self.factory() as db:
            jobs = await plan(
                db,
                self.settings,
                skip_nodes={
                    n for n, c in self.running.items() if c >= self.settings.poller_per_node
                },
            )
        started = 0
        for job in jobs:
            self.running[job.node_id] = self.running.get(job.node_id, 0) + 1
            task = asyncio.create_task(self._one(job))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
            started += 1
        return started

    async def flush_stats(self) -> None:
        a = self._acc
        if not a["nodes"] and not a["errors"]:
            return
        shard = self.settings.shard
        async with self.factory() as db:
            db.add(
                PollerCycle(
                    shard=f"{shard.index}/{shard.total}",
                    nodes=int(a["nodes"]),
                    items=int(a["items"]),
                    samples=int(a["samples"]),
                    errors=int(a["errors"]),
                    duration_ms=int(a["ms"] / max(a["nodes"], 1)),
                    lag_s=float(a["lag"]),
                )
            )
            await db.execute(
                text("DELETE FROM poller_cycle WHERE at < now() - CAST(:keep AS interval)"),
                {"keep": timedelta(days=KEEP_CYCLES_DAYS)},
            )
            await db.commit()
        self._acc = {"nodes": 0, "items": 0, "samples": 0, "errors": 0, "ms": 0, "lag": 0.0}

    async def drain(self) -> None:
        """Wait for the jobs in flight (tests, shutdown)."""
        while self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)


async def poller(ctx: WorkerContext) -> None:
    if ctx.db is None:
        raise RuntimeError("the poller needs the database")
    settings: Settings = ctx.settings
    try:
        async with ctx.db() as db:
            await series.apply_policies(db, settings.retention_raw_days, settings.retention_1h_days)
            await db.commit()
    except Exception as exc:  # the series still work without the policies
        log.warning("series_policies_failed", error=type(exc).__name__)
    p = Poller(ctx.db, settings)
    log.info("poller_ready", shard=settings.poller_shard, max_inflight=settings.poller_max_inflight)
    last_stats = time.monotonic()
    while True:
        try:
            await p.tick()
            if time.monotonic() - last_stats >= STATS_EVERY_S:
                last_stats = time.monotonic()
                await p.flush_stats()
        except Exception as exc:  # keep the loop alive
            log.warning("poller_tick_failed", error=type(exc).__name__)
        await asyncio.sleep(TICK_S)
