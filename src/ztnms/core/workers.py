"""Background tasks of the core itself (role ``worker``), run next to the module workers.

Each entry is a :class:`WorkerSpec`; the CLI starts them with a shared session factory and bus.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from ztnms.core.logging import get_logger
from ztnms.core.modules import LoadedModules, ProcessRole, WorkerContext, WorkerSpec

CORE_MODULE = "core"
AUDIT_PURGE_EVERY_S = 6 * 3600
SESSION_PURGE_EVERY_S = 3600
log = get_logger("ztnms.workers")


async def audit_retention(ctx: WorkerContext) -> None:
    """Delete audit entries older than ZTNMS_AUDIT_RETENTION_DAYS, a few times a day."""
    from ztnms.core import audit

    if ctx.db is None:
        raise RuntimeError("audit_retention needs a database session factory")
    while True:
        try:
            async with ctx.db() as db:
                deleted = await audit.purge(db, ctx.settings.audit_retention_days)
                await db.commit()
            if deleted:
                log.info("audit_purged", deleted=deleted)
        except Exception as exc:  # keep the worker alive; retried next cycle
            log.warning("audit_purge_failed", error=type(exc).__name__)
        await asyncio.sleep(AUDIT_PURGE_EVERY_S)


async def session_retention(ctx: WorkerContext) -> None:
    """Delete expired and idle sessions; nothing else removes the ones nobody comes back to."""
    from ztnms.core import auth

    if ctx.db is None:
        raise RuntimeError("session_retention needs a database session factory")
    while True:
        try:
            async with ctx.db() as db:
                deleted = await auth.purge_expired_sessions(
                    db, idle_timeout=timedelta(minutes=ctx.settings.session_idle_min)
                )
                await db.commit()
            if deleted:
                log.info("sessions_purged", deleted=deleted)
        except Exception as exc:  # keep the worker alive; retried next cycle
            log.warning("session_purge_failed", error=type(exc).__name__)
        await asyncio.sleep(SESSION_PURGE_EVERY_S)


async def document_extraction(ctx: WorkerContext) -> None:
    from ztnms.core.doc_index import extraction_worker

    await extraction_worker(ctx)


def core_workers(modules: LoadedModules | None = None) -> tuple[WorkerSpec, ...]:
    """Core tasks of the worker role. The onboarding pipeline runs the stages of ``modules``."""
    active = modules or LoadedModules(())

    async def pipeline(ctx: WorkerContext) -> None:
        from ztnms.core.pipeline import pipeline_worker

        await pipeline_worker(ctx, active)

    async def import_jobs(ctx: WorkerContext) -> None:
        from ztnms.core.import_jobs import import_job_worker

        await import_job_worker(ctx, active)

    return (
        WorkerSpec("audit_retention", ProcessRole.WORKER, audit_retention),
        WorkerSpec("session_retention", ProcessRole.WORKER, session_retention),
        WorkerSpec("documents", ProcessRole.WORKER, document_extraction),
        WorkerSpec("pipeline", ProcessRole.WORKER, pipeline),
        WorkerSpec("import_jobs", ProcessRole.WORKER, import_jobs),
    )
