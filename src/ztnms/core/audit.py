"""Audit log: who did what (ADR-023, ARCHITECTURE section 12.1).

Every write action of the web (core and modules) calls :func:`record` in the same transaction as the
change, so the change and its audit entry commit together. Values pass through :func:`scrub`, which
masks anything that looks like a secret: the audit log never holds passwords, keys or communities.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Select, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import AuditLog

MASK = "***"
# Field names whose values are never stored (substring match, case-insensitive).
_SECRET_RE = re.compile(
    r"pass|secret|key|token|community|csrf|hash|_enc$|cookie|credential_value", re.IGNORECASE
)
_MAX_TEXT = 500
_MAX_DEPTH = 4


@dataclass(frozen=True, slots=True)
class Actor:
    user_id: int | None
    username: str | None
    ip: str | None = None


SYSTEM = Actor(None, "sistema")


def scrub(value: Any, _depth: int = 0) -> Any:
    """JSON-safe copy of ``value`` with secret-looking fields masked and long text cut."""
    if _depth > _MAX_DEPTH:
        return "…"
    if isinstance(value, Mapping):
        return {
            str(k): (MASK if _SECRET_RE.search(str(k)) else scrub(v, _depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [scrub(v, _depth + 1) for v in value][:100]
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    return str(value)[:_MAX_TEXT]


async def record(
    db: AsyncSession,
    actor: Actor,
    action: str,
    *,
    object_type: str | None = None,
    object_id: object = None,
    summary: str = "",
    before: Mapping[str, Any] | None = None,
    after: Mapping[str, Any] | None = None,
) -> None:
    """Add an audit entry to ``db`` (committed with the caller's transaction)."""
    db.add(
        AuditLog(
            user_id=actor.user_id,
            username=(actor.username or "")[:64] or None,
            ip=actor.ip,
            action=action[:64],
            object_type=object_type[:32] if object_type else None,
            object_id=str(object_id)[:64] if object_id is not None else None,
            summary=summary[:_MAX_TEXT],
            before=scrub(before) if before is not None else None,
            after=scrub(after) if after is not None else None,
        )
    )


def changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """Only the fields that changed: ``(before_subset, after_subset)``."""
    keys = [k for k in after if before.get(k) != after.get(k)]
    keys += [k for k in before if k not in after]
    return {k: before.get(k) for k in keys}, {k: after.get(k) for k in keys}


async def purge(db: AsyncSession, retention_days: int) -> int:
    """Delete entries older than the retention (the only deletion the trigger allows)."""
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    direct = (
        await db.execute(text("SELECT has_table_privilege('audit_log', 'DELETE')"))
    ).scalar_one()
    if direct:
        await db.execute(text("SET LOCAL ztnms.audit_purge = 'on'"))
        result = await db.execute(
            text("DELETE FROM audit_log WHERE at < :cutoff"), {"cutoff": cutoff}
        )
        await db.execute(text("SET LOCAL ztnms.audit_purge = 'off'"))
        deleted = int(getattr(result, "rowcount", 0) or 0)
    else:  # the services' role: only through the function, which keeps the last 30 days
        return int(  # the function records the purge itself
            (
                await db.execute(text("SELECT ztnms_audit_purge(:days)"), {"days": retention_days})
            ).scalar_one()
        )
    if deleted:
        await record(
            db,
            SYSTEM,
            "audit.purge",
            summary=f"{deleted} entradas con más de {retention_days} días eliminadas por retención",
        )
    return deleted


@dataclass(frozen=True, slots=True)
class AuditFilter:
    username: str = ""
    action: str = ""  # prefix, e.g. "node." or "auth.login"
    object_type: str = ""
    text: str = ""
    since: datetime | None = None
    until: datetime | None = None


def _filtered(f: AuditFilter) -> Select[AuditLog]:
    stmt = select(AuditLog)
    if f.username:
        stmt = stmt.where(AuditLog.username == f.username)
    if f.action:
        stmt = stmt.where(AuditLog.action.startswith(f.action, autoescape=True))
    if f.object_type:
        stmt = stmt.where(AuditLog.object_type == f.object_type)
    if f.text:
        stmt = stmt.where(AuditLog.summary.icontains(f.text, autoescape=True))
    if f.since:
        stmt = stmt.where(AuditLog.at >= f.since)
    if f.until:
        stmt = stmt.where(AuditLog.at < f.until)
    return stmt


async def search(
    db: AsyncSession, f: AuditFilter, *, limit: int = 100, offset: int = 0
) -> tuple[list[AuditLog], int]:
    stmt = _filtered(f)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = await db.execute(
        stmt.order_by(AuditLog.at.desc(), AuditLog.id.desc()).limit(limit).offset(offset)
    )
    return list(rows.scalars()), int(total)


async def distinct_values(db: AsyncSession) -> dict[str, Sequence[str]]:
    users = await db.execute(
        select(AuditLog.username).where(AuditLog.username.is_not(None)).distinct()
    )
    types = await db.execute(
        select(AuditLog.object_type).where(AuditLog.object_type.is_not(None)).distinct()
    )
    return {
        "usernames": sorted(u for u in users.scalars() if u),
        "object_types": sorted(t for t in types.scalars() if t),
    }


CSV_HEADER = ("fecha_utc", "usuario", "ip", "accion", "objeto", "id", "resumen", "antes", "despues")


async def export_csv(db: AsyncSession, f: AuditFilter, *, max_rows: int = 100_000) -> str:
    import json

    stmt = _filtered(f).order_by(AuditLog.at.desc(), AuditLog.id.desc()).limit(max_rows)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_HEADER)
    for row in (await db.execute(stmt)).scalars():
        writer.writerow(
            [
                row.at.astimezone(UTC).isoformat(timespec="seconds"),
                row.username or "",
                row.ip or "",
                row.action,
                row.object_type or "",
                row.object_id or "",
                _csv_safe(row.summary),
                json.dumps(row.before, ensure_ascii=False) if row.before is not None else "",
                json.dumps(row.after, ensure_ascii=False) if row.after is not None else "",
            ]
        )
    return out.getvalue()


def _csv_safe(value: str) -> str:
    """Neutralise spreadsheet formula injection (=, +, -, @ at the start of a cell)."""
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value
