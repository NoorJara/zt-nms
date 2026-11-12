"""Background tasks of the core itself (role ``worker``), run next to the module workers.

Each entry is a :class:`WorkerSpec`; the CLI starts them with a shared session factory and bus.
"""

from __future__ import annotations

import asyncio

from ztnms.core.logging import get_logger
from ztnms.core.modules import ProcessRole, WorkerContext, WorkerSpec

CORE_MODULE = "core"
AUDIT_PURGE_EVERY_S = 6 * 3600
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


async def document_extraction(ctx: WorkerContext) -> None:
    from ztnms.core.doc_index import extraction_worker

    await extraction_worker(ctx)


def core_workers() -> tuple[WorkerSpec, ...]:
    """Core tasks of the worker role."""
    return (
        WorkerSpec("audit_retention", ProcessRole.WORKER, audit_retention),
        WorkerSpec("documents", ProcessRole.WORKER, document_extraction),
    )
