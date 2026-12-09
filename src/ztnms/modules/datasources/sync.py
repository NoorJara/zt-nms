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
    """Test the source and keep what it answered as the summary of the sync."""
    used_uri = source.uri
    outcome = await service.test_source(box, source)
    if not await cache.uri_unchanged(db, source.id, used_uri):
        return {"ok": False, "error": cache.CHANGED}  # nothing is recorded for the new address
    service.record_outcome(source, outcome)
    summary: dict[str, Any] = {"ok": outcome.ok}
    if outcome.ok:
        summary.update(version=outcome.version, counts=outcome.counts or {})
        started = datetime.now(UTC)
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
        source.last_sync_at = datetime.now(UTC)
    else:
        summary["error"] = outcome.error
    if not await cache.uri_unchanged(db, source.id, used_uri):
        await db.refresh(source)  # drops what this sync set on the row: it is not the new address's
        return {"ok": False, "error": cache.CHANGED}
    source.last_sync_summary = summary
    await db.flush()
    return summary
