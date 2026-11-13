"""Process role ``trapd`` (service ``zt-trapd``): listens for v2c traps until stopped."""

from __future__ import annotations

import asyncio

from ztnms.core.logging import get_logger
from ztnms.core.modules import WorkerContext
from ztnms.modules.alerting.trapd import Server

log = get_logger("ztnms.trapd")


async def trapd(ctx: WorkerContext) -> None:
    if ctx.db is None:
        raise RuntimeError("the trap receiver needs the database")
    server = Server(ctx.db, ctx.settings)
    await server.start()
    log.info("trapd_ready", bind=ctx.settings.trap_bind, port=server.bound_port)
    try:
        await asyncio.Event().wait()
    finally:
        await server.stop()
