"""Audit log viewer (admin only, read-only: there is no route that edits or deletes entries)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request, Response

from ztnms.core import audit, auth
from ztnms.web.app import render
from ztnms.web.deps import DB, require_permission

router = APIRouter(prefix="/admin/audit")
Auditor = Annotated[auth.SessionInfo, Depends(require_permission("core.audit.view"))]
PAGE = 100


def _day(value: str, *, end: bool = False) -> datetime | None:
    try:
        d = date.fromisoformat(value)
    except ValueError:
        return None
    start = datetime.combine(d, time.min, tzinfo=UTC)
    return start + timedelta(days=1) if end else start


def _filter(
    username: str, action: str, object_type: str, q: str, since: str, until: str
) -> audit.AuditFilter:
    return audit.AuditFilter(
        username=username.strip()[:64],
        action=action.strip()[:64],
        object_type=object_type.strip()[:32],
        text=q.strip()[:100],
        since=_day(since),
        until=_day(until, end=True),
    )


Q = Annotated[str, Query()]


@router.get("")
async def audit_page(
    request: Request,
    db: DB,
    info: Auditor,
    username: Q = "",
    action: Q = "",
    object_type: Q = "",
    q: Q = "",
    since: Q = "",
    until: Q = "",
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
) -> Response:
    f = _filter(username, action, object_type, q, since, until)
    rows, total = await audit.search(db, f, limit=PAGE, offset=(page - 1) * PAGE)
    params = {
        "username": username,
        "action": action,
        "object_type": object_type,
        "q": q,
        "since": since,
        "until": until,
    }
    return render(
        request,
        "audit.html",
        info,
        rows=rows,
        total=total,
        page=page,
        pages=max(1, (total + PAGE - 1) // PAGE),
        params=params,
        query=urlencode({k: v for k, v in params.items() if v}),
        choices=await audit.distinct_values(db),
    )


@router.get(".csv")
async def audit_csv(
    db: DB,
    info: Auditor,
    username: Q = "",
    action: Q = "",
    object_type: Q = "",
    q: Q = "",
    since: Q = "",
    until: Q = "",
) -> Response:
    body = await audit.export_csv(db, _filter(username, action, object_type, q, since, until))
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return Response(
        "﻿" + body,  # BOM so spreadsheet tools detect UTF-8
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="auditoria-{stamp}.csv"',
            "Cache-Control": "private, no-store",
        },
    )
