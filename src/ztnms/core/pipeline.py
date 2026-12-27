"""Onboarding pipeline (ARCHITECTURE section 4.9, ADR-026): runs, in the ``worker`` role, only the
stages that each node's policy asks for.

``node_stage`` is both the visible state and the queue: :func:`enqueue` marks stages ``pending`` and
wakes the worker through the bus (channel ``pipeline``); the worker claims a stage with an atomic
``UPDATE ... WHERE status = 'pending'``. A failed stage does not stop independent ones; stages that
depend on it become ``blocked``. Interrupted stages (worker restart) go back to ``pending``.

Concurrency: at most ``ZTNMS_DISCOVERY_MAX_PARALLEL`` nodes at once, and at most the policy's
``discovery_parallel`` among nodes that share the scope that set it (e.g. one site).
Re-discovery: every few minutes, nodes whose ``rediscovery_hours`` elapsed are queued again.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import policy as pol
from ztnms.core import weekly
from ztnms.core.bus import notify
from ztnms.core.config import Settings
from ztnms.core.logging import get_logger
from ztnms.core.models import Node, NodeStage
from ztnms.core.modules import (
    LoadedModules,
    PipelineStage,
    StageContext,
    StageOutcome,
    StageStatus,
    WorkerContext,
)

CHANNEL = "pipeline"
RESCHEDULE_EVERY_S = 600
STAGE_GRACE_S = 60
log = get_logger("ztnms.pipeline")

ACTIVE = (StageStatus.PENDING.value, StageStatus.RUNNING.value)


def dependents(stages: Sequence[PipelineStage], names: Iterable[str]) -> set[str]:
    """``names`` plus every stage that depends on them, transitively."""
    out = set(names)
    changed = True
    while changed:
        changed = False
        for st in stages:
            if st.name not in out and out & set(st.depends_on):
                out.add(st.name)
                changed = True
    return out


async def enqueue(
    db: AsyncSession,
    node_id: int,
    stages: Sequence[PipelineStage],
    *,
    only: Iterable[str] | None = None,
) -> list[str]:
    """Mark stages ``pending`` (all, or ``only`` + their dependents) and wake the worker when ``db``
    commits. Stages currently running are left alone (they will be re-run only if asked again
    after they finish)."""
    names = [st.name for st in stages]
    wanted = dependents(stages, only) if only is not None else set(names)
    wanted &= set(names)
    if not wanted:
        return []
    now = datetime.now(UTC)
    for name in names:
        if name not in wanted:
            continue
        stmt = insert(NodeStage).values(
            node_id=node_id, stage=name, status=StageStatus.PENDING.value, queued_at=now, result={}
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[NodeStage.node_id, NodeStage.stage],
            set_={"status": StageStatus.PENDING.value, "queued_at": now, "reason": None},
            where=NodeStage.status != StageStatus.RUNNING.value,
        )
        await db.execute(stmt)
    await notify(db, CHANNEL, str(node_id))
    return [n for n in names if n in wanted]


async def node_stages(db: AsyncSession, node_id: int) -> dict[str, NodeStage]:
    rows = (await db.execute(select(NodeStage).where(NodeStage.node_id == node_id))).scalars()
    return {r.stage: r for r in rows}


def summary(stages: Sequence[PipelineStage], rows: dict[str, NodeStage]) -> str:
    """One word for the node list: running > pending > failed > blocked > ok/skipped > none."""
    states = {rows[s.name].status for s in stages if s.name in rows}
    for status in ("running", "pending", "failed", "blocked"):
        if status in states:
            return status
    return "ok" if states else "none"


async def recover_interrupted(factory: async_sessionmaker[AsyncSession]) -> int:
    async with factory() as db:
        res = await db.execute(
            update(NodeStage)
            .where(NodeStage.status == StageStatus.RUNNING.value)
            .values(status=StageStatus.PENDING.value, reason="interrumpida: se reintenta")
        )
        await db.commit()
        return int(getattr(res, "rowcount", 0) or 0)


# A stage left «running» by a worker that is no longer running it (a refused write that closes the
# stage, a crash after the claim) is handed back after this long. One worker per installation: a
# «running» stage whose node has no task of this worker cannot be executing.
ORPHAN_AFTER_S = 30.0
FINISH_TRIES = 3
FINISH_RETRY_S = 1.0


async def reap_orphans(factory: async_sessionmaker[AsyncSession], owned: set[int]) -> int:
    """Return to «pending» the running stages that no task of this worker is executing."""
    async with factory() as db:
        res = await db.execute(
            update(NodeStage)
            .where(
                NodeStage.status == StageStatus.RUNNING.value,
                NodeStage.node_id.not_in(owned) if owned else true(),
                NodeStage.started_at < func.now() - timedelta(seconds=ORPHAN_AFTER_S),
            )
            .values(status=StageStatus.PENDING.value, reason="interrumpida: se reintenta")
        )
        await db.commit()
        return int(getattr(res, "rowcount", 0) or 0)


async def _claim(factory: async_sessionmaker[AsyncSession], node_id: int, stage: str) -> bool:
    async with factory() as db:
        res = await db.execute(
            update(NodeStage)
            .where(
                NodeStage.node_id == node_id,
                NodeStage.stage == stage,
                NodeStage.status == StageStatus.PENDING.value,
            )
            .values(
                status=StageStatus.RUNNING.value,
                started_at=func.now(),
                finished_at=None,
                attempts=NodeStage.attempts + 1,
                reason=None,
            )
        )
        await db.commit()
        return bool(getattr(res, "rowcount", 0))


async def _finish(
    factory: async_sessionmaker[AsyncSession],
    node_id: int,
    stage: str,
    status: StageStatus,
    reason: str | None,
    result: dict[str, Any],
    duration_ms: int | None,
) -> None:
    async with factory() as db:
        await db.execute(
            update(NodeStage)
            .where(NodeStage.node_id == node_id, NodeStage.stage == stage)
            .values(
                status=status.value,
                reason=reason,
                result=result,
                finished_at=func.now(),
                duration_ms=duration_ms,
            )
        )
        await db.commit()


async def _mark(
    factory: async_sessionmaker[AsyncSession],
    node_id: int,
    stage: str,
    status: StageStatus,
    reason: str,
) -> None:
    """Skip/block a pending stage without running it."""
    async with factory() as db:
        await db.execute(
            update(NodeStage)
            .where(
                NodeStage.node_id == node_id,
                NodeStage.stage == stage,
                NodeStage.status == StageStatus.PENDING.value,
            )
            .values(status=status.value, reason=reason, finished_at=func.now(), duration_ms=0)
        )
        await db.commit()


def _labels(stages: Sequence[PipelineStage]) -> dict[str, str]:
    return {st.name: st.label for st in stages}


async def process_node(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    stages: Sequence[PipelineStage],
    node_id: int,
) -> None:
    """Run the node's pending stages in order (each stage claimed atomically)."""
    labels = _labels(stages)
    for st in stages:
        async with factory() as db:
            node = await db.get(Node, node_id)
            if node is None:
                return
            rows = await node_stages(db, node_id)
            row = rows.get(st.name)
            if row is None or row.status != StageStatus.PENDING.value:
                continue
            policy = await pol.effective_policy(db, node, settings)
        bad = [
            d
            for d in st.depends_on
            if rows.get(d) is not None
            and rows[d].status in (StageStatus.FAILED.value, StageStatus.BLOCKED.value)
        ]
        if bad:
            await _mark(
                factory,
                node_id,
                st.name,
                StageStatus.BLOCKED,
                f"bloqueada por «{labels.get(bad[0], bad[0])}»",
            )
            continue
        waiting = [d for d in st.depends_on if rows.get(d) is not None and rows[d].status in ACTIVE]
        if waiting:
            continue  # a dependency is queued/running elsewhere; picked up on the next pass
        if st.enabled is not None and not st.enabled(policy):
            await _mark(factory, node_id, st.name, StageStatus.SKIPPED, "omitida por política")
            continue
        if not await _claim(factory, node_id, st.name):
            continue
        started = time.monotonic()
        limit = float(policy.get("discovery_max_seconds") or settings.discovery_max_seconds)
        try:
            outcome = await asyncio.wait_for(
                st.run(StageContext(node_id=node_id, db=factory, settings=settings, policy=policy)),
                timeout=limit + STAGE_GRACE_S,
            )
        except TimeoutError:
            outcome = StageOutcome(StageStatus.FAILED, f"superó el tiempo máximo ({limit:.0f} s)")
        except Exception as exc:  # a broken stage must not kill the worker
            log.exception("pipeline_stage_crashed", node_id=node_id, stage=st.name)
            outcome = StageOutcome(StageStatus.FAILED, f"error interno: {type(exc).__name__}")
        elapsed = int((time.monotonic() - started) * 1000)
        for attempt in range(1, FINISH_TRIES + 1):
            try:
                await _finish(
                    factory,
                    node_id,
                    st.name,
                    outcome.status,
                    outcome.reason,
                    dict(outcome.result),
                    elapsed,
                )
                break
            except Exception as exc:  # a transient database error must not leave the stage running
                log.warning(
                    "pipeline_finish_failed",
                    node_id=node_id,
                    stage=st.name,
                    attempt=attempt,
                    error=type(exc).__name__,
                )
                if attempt == FINISH_TRIES:
                    raise  # the scheduler hands the stage back once it is orphaned
                await asyncio.sleep(FINISH_RETRY_S)
        log.info(
            "pipeline_stage_done",
            node_id=node_id,
            stage=st.name,
            status=outcome.status.value,
            ms=elapsed,
        )


def _parallel_key(node: Node, policy: pol.EffectivePolicy) -> tuple[str, int]:
    origin = policy.origin("discovery_parallel") or "env"
    key = {
        "site": f"site:{node.site_id}",
        "role": f"role:{node.role}",
        "node": f"node:{node.id}",
    }.get(origin, "global")
    return key, int(policy.get("discovery_parallel") or 1)


async def pending_nodes(factory: async_sessionmaker[AsyncSession]) -> list[int]:
    async with factory() as db:
        rows = await db.execute(
            select(NodeStage.node_id)
            .where(NodeStage.status == StageStatus.PENDING.value)
            .group_by(NodeStage.node_id)
            .order_by(func.min(NodeStage.queued_at))
        )
        return [int(r[0]) for r in rows]


class Scheduler:
    """Starts node pipelines respecting the global and per-scope parallel limits."""

    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        stages: Sequence[PipelineStage],
    ) -> None:
        self.factory = factory
        self.settings = settings
        self.stages = stages
        self.running: dict[int, tuple[asyncio.Task[None], str]] = {}

    def _count(self, key: str) -> int:
        return sum(1 for _, k in self.running.values() if k == key)

    async def tick(self) -> int:
        """Start what may start now. Returns how many node pipelines were started."""
        for node_id, (task, _) in list(self.running.items()):
            if task.done():
                del self.running[node_id]
        started = 0
        reaped = await reap_orphans(self.factory, set(self.running))
        if reaped:
            log.warning("pipeline_orphan_stages_reaped", stages=reaped)
        for node_id in await pending_nodes(self.factory):
            if len(self.running) >= self.settings.discovery_max_parallel:
                break
            if node_id in self.running:
                continue
            async with self.factory() as db:
                node = await db.get(Node, node_id)
                if node is None:
                    continue
                policy = await pol.effective_policy(db, node, self.settings)
            key, limit = _parallel_key(node, policy)
            if key != "global" and self._count(key) >= limit:
                continue
            if key == "global" and len(self.running) >= limit:
                continue
            task = asyncio.create_task(
                process_node(self.factory, self.settings, self.stages, node_id)
            )
            self.running[node_id] = (task, key)
            started += 1
        return started

    async def drain(self) -> None:
        """Run until nothing is pending or running (tests, one-shot commands)."""
        while True:
            await self.tick()
            if not self.running:
                if not await pending_nodes(self.factory):
                    return
                await asyncio.sleep(0.05)
                continue
            await asyncio.wait([t for t, _ in self.running.values()], timeout=0.5)


async def schedule_rediscovery(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    stages: Sequence[PipelineStage],
    *,
    now: datetime | None = None,
) -> int:
    """Queue every node whose re-discovery interval elapsed since its last discovery: the policy's
    ``rediscovery_hours`` when one sets it, else ``ZTNMS_REDISCOVERY_INTERVAL_S`` (M10)."""
    queued = 0
    now = now or datetime.now(UTC)
    async with factory() as db:
        busy = select(NodeStage.node_id).where(NodeStage.status.in_(ACTIVE))
        nodes = list(
            (
                await db.execute(
                    select(Node).where(Node.id.not_in(busy), Node.origin != "internal")
                )
            ).scalars()
        )
        for node in nodes:
            policy = await pol.effective_policy(db, node, settings)
            # A policy that sets the hours wins; otherwise ZTNMS_REDISCOVERY_INTERVAL_S (M10).
            valued = policy.values["rediscovery_hours"]
            seconds = (
                settings.rediscovery_interval_s
                if valued.origin == "builtin"
                else int(valued.value or 0) * 3600
            )
            if seconds <= 0 or node.last_discovery_at is None:
                continue
            if now - node.last_discovery_at >= timedelta(seconds=seconds) and weekly.permits(
                policy.get("rediscovery_window"), now
            ):
                await enqueue(db, node.id, stages)
                queued += 1
        await db.commit()
    if queued:
        log.info("rediscovery_queued", nodes=queued)
    return queued


async def pipeline_worker(ctx: WorkerContext, modules: LoadedModules) -> None:
    if ctx.db is None or ctx.bus is None:
        raise RuntimeError("the pipeline worker needs the database and the bus")
    stages = modules.pipeline_stages
    recovered = await recover_interrupted(ctx.db)
    log.info("pipeline_worker_ready", stages=[s.name for s in stages], recovered=recovered)
    if not stages:
        await asyncio.Event().wait()  # nothing to run with the active modules; stay alive
    sched = Scheduler(ctx.db, ctx.settings, stages)
    last_resched = 0.0
    async for _wakeup in ctx.bus.wakeups(CHANNEL, interval=5):
        try:
            if time.monotonic() - last_resched >= RESCHEDULE_EVERY_S:
                last_resched = time.monotonic()
                await schedule_rediscovery(ctx.db, ctx.settings, stages)
            await sched.tick()
        except Exception as exc:  # keep the worker alive; retried on the next wakeup
            log.warning("pipeline_tick_failed", error=type(exc).__name__)
