"""The ``poller`` worker (process role ``poller``): a tick loop that starts one job per node with
due items, bounded per node and globally, and records its own health every minute (ADR-023)."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import timedelta
from functools import partial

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
    Reading,
    plan,
    run_job,
    snmp_reader,
)

log = get_logger("ztnms.poller")
TICK_S = 2.0
START_SPACING_S = 0.01
REFILL_COALESCE_S = 0.05
STATS_EVERY_S = 60.0
KEEP_CYCLES_DAYS = 7


@dataclass(slots=True)
class _CycleStats:
    nodes: int = 0
    items: int = 0
    samples: int = 0
    errors: int = 0
    ms: int = 0
    lag: float = 0.0

    def merge(self, other: _CycleStats) -> None:
        self.nodes += other.nodes
        self.items += other.items
        self.samples += other.samples
        self.errors += other.errors
        self.ms += other.ms
        self.lag = max(self.lag, other.lag)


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
        self.cli_reader: Reader = self._cli_read
        self.cli_slots = asyncio.Semaphore(settings.poller_cli_sessions)
        self.running_cli: set[int] = set()  # nodes with a CLI read in flight (one at a time)
        self.running: dict[int, int] = {}  # node_id -> jobs in flight
        # monitored items reserved by a job in flight: never planned twice, and released when the
        # job ends however it ends (answer, error, cancel): a failed item can be planned again
        self.reserved: set[int] = set()
        self.tasks: set[asyncio.Task[None]] = set()
        self._tick_lock = asyncio.Lock()
        self._refill = asyncio.Event()
        self._refill_lanes: set[str] = set()
        self._next_start = {"snmp": 0.0, "cli": 0.0}
        self.inflight = asyncio.Semaphore(settings.poller_max_inflight)
        self._acc = _CycleStats()
        self._since = time.monotonic()

    async def _cli_read(self, job: NodeJob) -> Reading:
        """Read the CLI items of one node: its commands (by key, from the profile's closed list)
        run in ONE read-only session and each item pulls its value out with its regex."""
        from ztnms.core import cli_items
        from ztnms.core.custom_items import CustomItemError
        from ztnms.core.models import Node
        from ztnms.modules.cli import service as cli_service
        from ztnms.modules.cli.access import CliNotConfiguredError
        from ztnms.modules.discovery.service import catalog

        # the database is used ONLY to prepare (validate keys, resolve credentials): the session
        # is closed before the device is contacted, so a slow device holds no PostgreSQL connection
        async with self.factory() as db:
            node = await db.get(Node, job.node_id)
            profile = catalog().get((node.profile_id if node else None) or "")
            spec = profile.cli if profile else None
            if node is None or spec is None:
                return Reading(False, "este equipo no tiene lista de comandos CLI")
            keys = sorted({str(i.attrs.get("cli_key") or "") for i in job.items})
            try:
                prep = await cli_service.prepare(db, self.settings, node, spec, keys, use="item")
            except CliNotConfiguredError as exc:
                return Reading(False, str(exc)[:200])
            except cli_service.CliRefusedError as exc:
                return Reading(False, f"comando rechazado: {exc}"[:200])
        results, _access = await cli_service.execute(prep, self.settings)
        await cli_service.finish(self.factory, prep)  # host keys to verify, events, alerts
        by_key = {r.key: r for r in results}
        if results and not any(r.ok for r in results) and len(by_key) == len(results):
            first = results[0].error or "sin respuesta"
            if all(r.error == first for r in results):
                return Reading(False, first[:200])
        reading = Reading(True)
        for it in job.items:
            res = by_key.get(str(it.attrs.get("cli_key") or ""))
            if res is None or not res.ok:
                reading.item_errors[it.oid] = f"el comando falló: {(res.error if res else '')}"[
                    :200
                ]
                continue
            try:
                value = await cli_items.extract_bounded_async(
                    res.output,
                    str(it.attrs.get("cli_regex") or ""),
                    str(it.attrs.get("cli_mode") or "valor"),
                    it.vtype,
                )
            except CustomItemError as exc:
                reading.item_errors[it.oid] = str(exc)[:200]
                continue
            if value is None:
                reading.item_errors[it.oid] = "la expresión no encontró nada en la salida"
            else:
                reading.values[it.oid] = value  # type: ignore[assignment]
        return reading

    async def _cli_busy(self, _job: NodeJob) -> Reading:
        return Reading(
            False,
            f"cola CLI llena: sin cupo en {self.settings.poller_cli_wait_s:g} s "
            "(equipos lentos o muchas sesiones)",
        )

    async def _stagger(self, lane: str) -> None:
        now = time.monotonic()
        start = max(now, self._next_start[lane])
        self._next_start[lane] = start + START_SPACING_S
        if start > now:
            await asyncio.sleep(start - now)

    async def wait_for_work(self) -> None:
        try:
            await asyncio.wait_for(self._refill.wait(), timeout=TICK_S)
        except TimeoutError:
            return
        self._refill.clear()
        await asyncio.sleep(REFILL_COALESCE_S)

    async def _one(self, job: NodeJob, queued_at: float) -> None:
        try:
            if job.kind == "cli":
                # its own lane: a CLI job never takes a place of the SNMP lane, and it waits for
                # a CLI slot a bounded time (then it is an error of its own, not a stuck task)
                try:
                    await asyncio.wait_for(
                        self.cli_slots.acquire(), self.settings.poller_cli_wait_s
                    )
                except TimeoutError:
                    res = await run_job(
                        self.factory, job, self._cli_busy, self.baselines, queued_at=queued_at
                    )
                else:
                    try:
                        await self._stagger("cli")
                        res = await run_job(
                            self.factory, job, self.cli_reader, self.baselines, queued_at=queued_at
                        )
                    finally:
                        self.cli_slots.release()
            else:
                async with self.inflight:
                    await self._stagger("snmp")
                    res = await run_job(
                        self.factory, job, self.reader, self.baselines, queued_at=queued_at
                    )
            self._record(job, res)
        except Exception as exc:  # one broken node must never stop the poller
            log.warning("poll_job_failed", node_id=job.node_id, error=type(exc).__name__)
            self._acc.errors += len(job.items)

    def _finished(self, job: NodeJob, task: asyncio.Task[None]) -> None:
        # A task cancelled before its first step never enters _one().
        self.tasks.discard(task)
        self.reserved.difference_update(i.monitored_id for i in job.items)
        if job.kind == "cli":
            self.running_cli.discard(job.node_id)
        else:
            left = self.running[job.node_id] - 1
            if left:
                self.running[job.node_id] = left
            else:
                self.running.pop(job.node_id)
        if job.kind in self._refill_lanes:
            self._refill.set()

    def _record(self, job: NodeJob, res: JobResult) -> None:
        a = self._acc
        a.nodes += 1
        a.items += len(job.items)
        a.samples += len(res.numeric) + len(res.states)
        a.errors += res.errors
        a.ms += res.duration_ms
        a.lag = max(a.lag, res.lag_s)

    async def tick(self) -> int:
        """Plan and start due jobs without racing another tick on the same shard worker."""
        async with self._tick_lock:
            return await self._tick()

    async def _tick(self) -> int:
        room = {
            "snmp": max(0, 2 * self.settings.poller_max_inflight - sum(self.running.values())),
            "cli": max(0, 2 * self.settings.poller_cli_sessions - len(self.running_cli)),
        }
        async with self.factory() as db:
            jobs = await plan(
                db,
                self.settings,
                skip_nodes={
                    n for n, c in self.running.items() if c >= self.settings.poller_per_node
                },
                skip_cli_nodes=set(self.running_cli),
                skip_items=set(self.reserved),
                limits=room,
            )
        started = 0
        self._refill_lanes = {
            lane
            for lane, capacity in room.items()
            if sum(job.kind == lane for job in jobs) == capacity
        }
        for job in jobs:
            if job.kind == "cli":
                self.running_cli.add(job.node_id)
            else:
                self.running[job.node_id] = self.running.get(job.node_id, 0) + 1
            self.reserved.update(i.monitored_id for i in job.items)  # before anything can await
            task = asyncio.create_task(self._one(job, time.monotonic()))
            self.tasks.add(task)
            task.add_done_callback(partial(self._finished, job))
            started += 1
        return started

    async def flush_stats(self) -> None:
        a = self._acc
        if not a.nodes and not a.errors:
            return
        # Jobs can complete while SQL or commit is in flight. They belong to the new window.
        self._acc = _CycleStats()
        shard = self.settings.shard
        committed = False
        try:
            async with self.factory() as db:
                db.add(
                    PollerCycle(
                        shard=f"{shard.index}/{shard.total}",
                        nodes=a.nodes,
                        items=a.items,
                        samples=a.samples,
                        errors=a.errors,
                        duration_ms=a.ms // max(a.nodes, 1),
                        lag_s=a.lag,
                    )
                )
                await db.execute(
                    text("DELETE FROM poller_cycle WHERE at < now() - CAST(:keep AS interval)"),
                    {"keep": timedelta(days=KEEP_CYCLES_DAYS)},
                )
                await db.commit()
                committed = True
        except (Exception, asyncio.CancelledError):
            if not committed:
                self._acc.merge(a)
            raise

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
        await p.wait_for_work()
