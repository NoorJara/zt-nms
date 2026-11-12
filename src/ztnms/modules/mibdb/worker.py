"""``worker`` task of mibdb: compile queued MIB imports (woken by the bus, or every 30 s)."""

from __future__ import annotations

from ztnms.core.logging import get_logger
from ztnms.core.modules import WorkerContext
from ztnms.modules.mibdb.imports import (
    CHANNEL,
    MibdbSettings,
    claim_next,
    process_import,
    recover_interrupted,
)

log = get_logger("ztnms.mibdb.worker")


async def import_worker(ctx: WorkerContext) -> None:
    if ctx.db is None or ctx.bus is None:
        raise RuntimeError("mibdb import worker needs the database and the bus")
    settings = MibdbSettings()
    await recover_interrupted(ctx.db)
    log.info("mib_import_worker_ready", import_dir=settings.import_dir)
    while True:
        while (imp_id := await claim_next(ctx.db)) is not None:
            await process_import(ctx.db, imp_id, settings)
        async for _wakeup in ctx.bus.wakeups(CHANNEL, interval=30):
            break
