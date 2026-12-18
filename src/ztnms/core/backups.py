"""Database backups as seen by the application (ADR-027 D2).

The ``zt-backup`` service (pg_dump in the database image) does the work; the application only lists
runs, reads the service heartbeat and queues "backup now" requests.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import AppSetting, BackupRun

HEARTBEAT_KEY = "backup.heartbeat"
HEARTBEAT_STALE = timedelta(minutes=3)
LAST_OK_STALE = timedelta(hours=26)


class BackupError(Exception):
    """User-facing error."""


@dataclass(frozen=True, slots=True)
class BackupStatus:
    service_alive: bool
    heartbeat_at: datetime | None
    writable: bool | None
    schedule: dict[str, Any]
    last_ok: BackupRun | None
    pending: bool
    free_pct: float | None = None  # free space of the backup folder, as the service measured it

    @property
    def last_ok_stale(self) -> bool:
        return self.last_ok is None or (
            self.last_ok.finished_at is not None
            and datetime.now(UTC) - self.last_ok.finished_at > LAST_OK_STALE
        )


async def recent_runs(db: AsyncSession, limit: int = 30) -> list[BackupRun]:
    stmt = select(BackupRun).order_by(BackupRun.requested_at.desc(), BackupRun.id.desc())
    return list((await db.execute(stmt.limit(limit))).scalars())


async def status(db: AsyncSession) -> BackupStatus:
    hb = await db.get(AppSetting, HEARTBEAT_KEY)
    value: dict[str, Any] = hb.value if hb is not None and isinstance(hb.value, dict) else {}
    at = _parse(value.get("at"))
    last_ok = (
        await db.execute(
            select(BackupRun)
            .where(BackupRun.status == "ok")
            .order_by(BackupRun.finished_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    pending = (
        await db.execute(
            select(BackupRun.id).where(BackupRun.status.in_(("requested", "running"))).limit(1)
        )
    ).first() is not None
    return BackupStatus(
        service_alive=at is not None and datetime.now(UTC) - at < HEARTBEAT_STALE,
        heartbeat_at=at,
        writable=value.get("writable"),
        schedule={k: value.get(k) for k in ("time", "keep", "tz")},
        last_ok=last_ok,
        pending=pending,
        free_pct=value.get("free_pct"),
    )


async def request_backup(db: AsyncSession, user_id: int | None) -> BackupRun:
    """Queue a manual backup (one at a time)."""
    busy = (
        await db.execute(
            select(BackupRun.id).where(BackupRun.status.in_(("requested", "running"))).limit(1)
        )
    ).first()
    if busy is not None:
        raise BackupError("Ya hay un respaldo pendiente o en curso.")
    run = BackupRun(kind="manual", status="requested", requested_by=user_id)
    db.add(run)
    await db.flush()
    return run


def _parse(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
