"""Periodic LLDP refresh (ADR-033): queue the ``lldp`` stage of nodes whose last run is older
than the policy's ``topology_refresh_hours`` (default 12). The ``pipeline`` worker runs it."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import pipeline
from ztnms.core import policy as pol
from ztnms.core.config import Settings
from ztnms.core.logging import get_logger
from ztnms.core.models import Node, NodeStage
from ztnms.core.modules import PipelineStage, WorkerContext, load_modules
from ztnms.core.policy import Category

log = get_logger("ztnms.topology")
CHECK_EVERY_S = 300


async def queue_due(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    stages: tuple[PipelineStage, ...],
) -> int:
    queued = 0
    now = datetime.now(UTC)
    async with factory() as db:
        rows = {
            r.node_id: r
            for r in (
                await db.execute(select(NodeStage).where(NodeStage.stage == "lldp"))
            ).scalars()
        }
        for node in (await db.execute(select(Node).where(Node.origin != "internal"))).scalars():
            row = rows.get(node.id)
            if row is not None and row.status in pipeline.ACTIVE:
                continue
            policy = await pol.effective_policy(db, node, settings)
            if not policy.part_enabled(Category.LLDP):
                continue
            hours = int(policy.get("topology_refresh_hours") or 12)
            last = row.finished_at if row is not None else None
            if last is None or now - last >= timedelta(hours=hours):
                if row is None and node.profile_id is None:
                    continue  # not identified yet: the node's own pipeline will queue the stage
                await pipeline.enqueue(db, node.id, stages, only=["lldp"])
                queued += 1
        await db.commit()
    if queued:
        log.info("lldp_refresh_queued", nodes=queued)
    return queued


async def lldp_refresh(ctx: WorkerContext) -> None:
    if ctx.db is None:
        raise RuntimeError("the lldp_refresh worker needs the database")
    stages = load_modules(ctx.settings.module_names).pipeline_stages
    while True:
        try:
            await queue_due(ctx.db, ctx.settings, stages)
        except Exception as exc:  # keep the worker alive
            log.warning("lldp_refresh_failed", error=type(exc).__name__)
        await asyncio.sleep(CHECK_EVERY_S)


async def descriptor_refresh(ctx: WorkerContext) -> None:
    """Every ``ZTNMS_DESCRIPTOR_EVERY_S``: recompute the links inferred from interface descriptions
    for all nodes (new POPs, new aliases and new LLDP neighbours change them). No network I/O."""
    from ztnms.modules.topology import descriptors

    if ctx.db is None:
        raise RuntimeError("the descriptor_links worker needs the database")
    while True:
        try:
            async with ctx.db() as db:
                stats = await descriptors.rebuild(db, ctx.settings)
                await db.commit()
            if stats["links"] or stats["removed"]:
                log.info("descriptor_links_updated", **stats)
        except Exception as exc:  # keep the worker alive; retried next cycle
            log.warning("descriptor_links_failed", error=type(exc).__name__)
        await asyncio.sleep(ctx.settings.descriptor_every_s)
