"""Periodic work on a source: refresh its status and write the snapshot (M12, ADR-045)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.crypto import SecretBox
from ztnms.core.logging import get_logger
from ztnms.core.models import DataSource
from ztnms.modules.datasources import cache, service

log = get_logger("ztnms.datasources")


async def sync_source(db: AsyncSession, box: SecretBox, source: DataSource) -> dict[str, Any]:
    """Test the source and keep what it answered as the summary of the sync.

    Nothing is written to the row, and so no lock is taken, until every remote answer is in: the
    row is locked once, at the end, and only for the local writes."""
    used_generation = source.generation
    outcome = await service.test_source(box, source)  # remote, no lock
    summary: dict[str, Any] = {"ok": outcome.ok}
    started = datetime.now(UTC)
    if outcome.ok:
        summary.update(version=outcome.version, counts=outcome.counts or {})
        try:
            from ztnms.modules.datasources import transport

            # Keep the successful connection check even if local cache writes fail.
            async with db.begin_nested():
                snapshot = await transport.snapshot(db, box, source)
            summary["snapshot"] = snapshot
        except Exception as exc:  # the status is good; the snapshot can be retried
            log.warning("datasource_snapshot_failed", source=source.name, error=type(exc).__name__)
            summary["snapshot"] = {"error": type(exc).__name__}
        summary["seconds"] = round((datetime.now(UTC) - started).total_seconds(), 1)
    else:
        summary["error"] = outcome.error
    if not await cache.unchanged(db, source.id, used_generation):  # locks the row from here on
        return {"ok": False, "error": cache.CHANGED}  # nothing is recorded for the new generation
    service.record_outcome(source, outcome)
    if outcome.ok:
        source.last_sync_at = datetime.now(UTC)
    source.last_sync_summary = summary
    await db.flush()
    return summary
