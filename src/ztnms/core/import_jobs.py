"""Background execution of a confirmed Excel import (M8, ADR-037 D4).

``create_job`` records the job when the operator confirms the preview; the ``import_jobs`` worker
claims it, creates POPs and nodes in chunks (one commit per chunk: the progress is visible and a
crash resumes where it stopped, because each candidate's own status is the checkpoint), and, if the
operator asked for it, queues the onboarding of the new nodes in WAVES: never more than
``ZTNMS_IMPORT_DISCOVERY_CONCURRENCY`` nodes are being onboarded at once, so importing thousands of
nodes does not launch thousands of SNMP sessions together.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import audit, candidates, pipeline
from ztnms.core.logging import get_logger
from ztnms.core.models import ImportJob, NodeCandidate, NodeStage
from ztnms.core.modules import LoadedModules, PipelineStage, WorkerContext

log = get_logger("ztnms.import")
CHUNK = 300
POLL_S = 2.0
STALE_AFTER = timedelta(minutes=2)  # a running job whose worker died is taken over after this
ACTIVE = pipeline.ACTIVE


async def create_job(
    db: AsyncSession, batch: str, *, user_id: int | None, discover: bool
) -> ImportJob:
    """Queue the confirmation of the pending candidates of ``batch`` (one live job per batch)."""
    live = (
        await db.execute(
            select(ImportJob).where(
                ImportJob.batch == batch, ImportJob.status.in_(("queued", "running"))
            )
        )
    ).scalar_one_or_none()
    if live is not None:
        return live
    pending = (
        await db.execute(
            select(func.count())
            .select_from(NodeCandidate)
            .where(NodeCandidate.batch == batch, NodeCandidate.status == candidates.Status.PENDING)
        )
    ).scalar_one()
    if not pending:
        raise candidates.CandidateError("No hay candidatos pendientes en esta carga.")
    job = ImportJob(batch=batch, user_id=user_id, discover=discover, total=int(pending))
    db.add(job)
    await db.flush()
    return job


async def latest_job(db: AsyncSession, batch: str) -> ImportJob | None:
    return (
        await db.execute(
            select(ImportJob).where(ImportJob.batch == batch).order_by(ImportJob.id.desc()).limit(1)
        )
    ).scalar_one_or_none()


async def claim(factory: async_sessionmaker[AsyncSession]) -> int | None:
    """The oldest queued job, or a running one nobody has touched for ``STALE_AFTER``."""
    async with factory() as db:
        stale = datetime.now(UTC) - STALE_AFTER
        row = (
            await db.execute(
                select(ImportJob)
                .where(
                    (ImportJob.status == "queued")
                    | ((ImportJob.status == "running") & (ImportJob.heartbeat_at < stale))
                )
                .order_by(ImportJob.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        now = datetime.now(UTC)
        row.status = "running"
        row.heartbeat_at = now
        row.started_at = row.started_at or now
        await db.commit()
        return int(row.id)


async def _finish(
    factory: async_sessionmaker[AsyncSession], job_id: int, status: str, message: str
) -> None:
    async with factory() as db:
        job = await db.get(ImportJob, job_id)
        if job is None:
            return
        job.status, job.message, job.finished_at = status, message[:300], datetime.now(UTC)
        await audit.record(
            db,
            audit.Actor(job.user_id, None),
            "import.finished",
            object_type="candidate_batch",
            object_id=job.batch,
            summary=f"Importación {status}: {job.nodes_created} nodos creados",
            after={  # counts only
                "status": status,
                "rows": job.total,
                "processed": job.done,
                "nodes_created": job.nodes_created,
                "discovery_queued": job.discover_cursor,
            },
        )
        await db.commit()


async def run_job(
    factory: async_sessionmaker[AsyncSession],
    job_id: int,
    stages: Sequence[PipelineStage],
    *,
    concurrency: int,
    poll_s: float = POLL_S,
    console_active: bool = True,
) -> None:
    """Run (or resume) one job to its end."""
    # phase 1: POPs and nodes, chunk by chunk
    while True:
        async with factory() as db:
            job = await db.get(ImportJob, job_id)
            assert job is not None  # noqa: S101 - claimed a moment ago
            if job.cancel_requested:
                await db.commit()
                await _finish(factory, job_id, "cancelled", "cancelada por el operador")
                return
            if job.phase != "create":
                break
            rows = list(
                (
                    await db.execute(
                        select(NodeCandidate)
                        .where(
                            NodeCandidate.batch == job.batch,
                            NodeCandidate.status == candidates.Status.PENDING,
                        )
                        .order_by(NodeCandidate.line_no, NodeCandidate.id)
                        .limit(CHUNK)
                    )
                ).scalars()
            )
            if not rows:
                job.phase = "discover" if job.discover else "create"
                if not job.discover:
                    created_total = job.nodes_created
                    await db.commit()
                    await _finish(factory, job_id, "done", f"{created_total} nodos creados")
                    return
                job.to_discover = await _count_new_nodes(db, job.batch)
                job.heartbeat_at = datetime.now(UTC)
                await db.commit()
                break
            if job.user_id is None:  # the account that confirmed no longer exists
                for row in rows:
                    row.status = candidates.Status.INVALID
                    row.problem = "quien confirmó la carga ya no existe: no se aplicó"
                created = []
            else:
                created = await candidates.confirm_rows(
                    db, rows, user_id=job.user_id, console_active=console_active
                )
            job.done += len(rows)
            job.nodes_created += len(created)
            job.heartbeat_at = datetime.now(UTC)
            await db.commit()
    # phase 2: onboarding in waves
    while True:
        async with factory() as db:
            job = await db.get(ImportJob, job_id)
            assert job is not None  # noqa: S101
            if job.cancel_requested:
                await db.commit()
                await _finish(factory, job_id, "cancelled", "cancelada por el operador")
                return
            ids = await _new_node_ids(db, job.batch)
            active = await _active_nodes(db, job.batch)
            room = max(0, concurrency - active)
            wave = ids[job.discover_cursor : job.discover_cursor + room]
            for node_id in wave:
                await pipeline.enqueue(db, node_id, stages)
            job.discover_cursor += len(wave)
            job.discovered = max(0, job.discover_cursor - active)
            job.heartbeat_at = datetime.now(UTC)
            finished = job.discover_cursor >= len(ids) and active == 0 and not wave
            if finished:
                job.discovered = len(ids)
            created_total = job.nodes_created
            await db.commit()
        if finished:
            await _finish(
                factory, job_id, "done", f"{created_total} nodos creados, {len(ids)} incorporados"
            )
            return
        await asyncio.sleep(poll_s)


async def _count_new_nodes(db: AsyncSession, batch: str) -> int:
    return len(await _new_node_ids(db, batch))


async def _new_node_ids(db: AsyncSession, batch: str) -> list[int]:
    """Nodes this import CREATED (updated ones were onboarded before), in file order."""
    rows = await db.execute(
        select(NodeCandidate.node_id)
        .where(
            NodeCandidate.batch == batch,
            NodeCandidate.status == candidates.Status.ADDED,
            NodeCandidate.node_id.is_not(None),
            text("node_candidate.data->>'action' = 'create'"),
        )
        .order_by(NodeCandidate.line_no, NodeCandidate.id)
    )
    return [int(n) for (n,) in rows if n is not None]


async def _active_nodes(db: AsyncSession, batch: str) -> int:
    stmt = (
        select(func.count(func.distinct(NodeStage.node_id)))
        .join(NodeCandidate, NodeCandidate.node_id == NodeStage.node_id)
        .where(NodeCandidate.batch == batch, NodeStage.status.in_(ACTIVE))
    )
    return int((await db.execute(stmt)).scalar_one())


async def request_cancel(db: AsyncSession, batch: str) -> bool:
    res = await db.execute(
        update(ImportJob)
        .where(ImportJob.batch == batch, ImportJob.status.in_(("queued", "running")))
        .values(cancel_requested=True)
    )
    return bool(res.rowcount)  # type: ignore[attr-defined]


async def import_job_worker(ctx: WorkerContext, modules: LoadedModules) -> None:
    """Role ``worker``: run queued import jobs one at a time."""
    if ctx.db is None:
        raise RuntimeError("the import worker needs a database session factory")
    stages = modules.pipeline_stages
    log.info("import_worker_ready", concurrency=ctx.settings.import_discovery_concurrency)
    while True:
        try:
            job_id = await claim(ctx.db)
        except Exception as exc:  # keep the worker alive
            log.warning("import_claim_failed", error=type(exc).__name__)
            job_id = None
        if job_id is None:
            await asyncio.sleep(POLL_S)
            continue
        log.info("import_job_started", job_id=job_id)
        try:
            await run_job(
                ctx.db,
                job_id,
                stages,
                concurrency=ctx.settings.import_discovery_concurrency,
                console_active=modules.get("cli") is not None,
            )
        except Exception as exc:
            log.warning("import_job_failed", job_id=job_id, error=type(exc).__name__)
            await _finish(ctx.db, job_id, "failed", f"error interno: {type(exc).__name__}")


def job_dict(job: ImportJob) -> dict[str, Any]:
    pct = 100 if job.status == "done" else (job.done * 100 // job.total if job.total else 0)
    return {
        "id": job.id,
        "status": job.status,
        "phase": job.phase,
        "total": job.total,
        "done": job.done,
        "percent": pct,
        "nodes_created": job.nodes_created,
        "discover": job.discover,
        "to_discover": job.to_discover,
        "queued_for_discovery": job.discover_cursor,
        "discovered": job.discovered,
        "message": job.message,
    }
