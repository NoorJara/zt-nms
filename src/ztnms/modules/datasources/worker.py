"""Worker of the ``datasources`` module: keeps every active source's status fresh and writes its
snapshot when ``sync_interval_s`` has passed (M12, ADR-045)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core.config import Settings
from ztnms.core.logging import get_logger
from ztnms.modules.datasources import service, sync

log = get_logger("ztnms.datasources")
CHECK_EVERY_S = 60


async def run_once(factory: async_sessionmaker[AsyncSession], settings: Settings) -> int:
    """Sync the active sources that are due. Returns how many were synced."""
    done = 0
    try:
        box = service.secret_box(settings.secret_key)
    except service.SourceFormError as exc:
        log.warning("datasources_no_key", error=str(exc))
        return 0
    async with factory() as db:
        for source in await service.list_sources(db, only_active=True):
            last = source.last_sync_at or source.last_checked_at
            due = last is None or datetime.now(UTC) - last >= timedelta(
                seconds=source.sync_interval_s
            )
            if source.last_status == "unreachable":
                due = True  # retry each cycle: the status must come back on its own
            if not due:
                continue
            try:
                await sync.sync_source(db, box, source)
                done += 1
            except Exception as exc:  # one source never stops the others
                log.warning("datasource_sync_failed", source=source.name, error=type(exc).__name__)
            await db.commit()
    return done


async def run(factory: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    while True:
        try:
            await run_once(factory, settings)
        except Exception as exc:  # keep the worker alive
            log.warning("datasources_worker_failed", error=type(exc).__name__)
        await asyncio.sleep(CHECK_EVERY_S)
