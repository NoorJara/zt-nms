"""Database backups page (admin): status of the zt-backup service, recent runs, "backup now"."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse

from ztnms.core import auth, backups
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

router = APIRouter(prefix="/admin/backups")
Manager = Annotated[auth.SessionInfo, Depends(require_permission("core.backups.manage"))]


async def _page(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: object
) -> Response:
    settings = get_state(request).settings
    return render(
        request,
        "backups.html",
        info,
        st=await backups.status(db),
        runs=await backups.recent_runs(db),
        config={
            "time": settings.backup_time,
            "keep": settings.backup_keep,
            "dir": settings.backup_dir,
            "tz": settings.tz,
        },
        status_code=status_code,
        **ctx,
    )


@router.get("")
async def backups_page(request: Request, db: DB, info: Manager) -> Response:
    return await _page(request, db, info, queued=request.query_params.get("queued") == "1")


@router.post("/run", dependencies=[CSRF])
async def backup_now(request: Request, db: DB, info: Manager) -> Response:
    try:
        async with db.begin_nested():
            run = await backups.request_backup(db, info.user.id)
    except backups.BackupError as exc:
        return await _page(request, db, info, error=str(exc), status_code=409)
    await audit_action(
        request,
        db,
        "backup.request",
        object_type="backup_run",
        object_id=run.id,
        summary="Respaldo manual solicitado",
    )
    await db.commit()
    return RedirectResponse("/admin/backups?queued=1", status_code=303)
