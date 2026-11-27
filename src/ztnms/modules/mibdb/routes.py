"""Pages (/m/mibdb) and API (/api/v1/mibdb) of the MIB database: search and resolve OIDs/names,
browse modules, and import vendor MIBs (files, ZIP or a server folder; admin)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from ztnms.core import auth
from ztnms.core.bus import notify
from ztnms.modules.mibdb.imports import (
    CHANNEL,
    MibdbSettings,
    MibImportError,
    list_folders,
    queue_folder,
    queue_upload,
)
from ztnms.modules.mibdb.models import MibImport, MibModule, MibNotification, MibObject, MibSource
from ztnms.modules.mibdb.resolver import ResolveError, get_index
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Viewer = Annotated[auth.SessionInfo, Depends(require_permission("mibdb.view"))]
Importer = Annotated[auth.SessionInfo, Depends(require_permission("mibdb.import"))]
CHUNK = 1024 * 1024

pages = APIRouter()
api = APIRouter()


def _settings() -> MibdbSettings:
    return MibdbSettings()


def _can_import(request: Request, info: auth.SessionInfo) -> bool:
    from ztnms.core.roles import UserRole

    need = get_state(request).permissions.get("mibdb.import", UserRole.ADMIN)
    return UserRole(info.user.role).at_least(need)


async def _search(db: DB, q: str) -> tuple[dict[str, Any] | None, list[Any]]:
    resolved: dict[str, Any] | None = None
    index = await get_index(db)
    try:
        if q[:1].isdigit() or q.startswith("."):
            resolved = index.resolve(q).as_dict()
        else:
            resolved = index.resolve(index.to_oid(q)).as_dict()
    except ResolveError:
        resolved = None
    like = f"%{q}%"
    rows = (
        await db.execute(
            select(
                MibObject.id,
                MibObject.name,
                MibObject.oid,
                MibObject.kind,
                MibObject.nodetype,
                MibModule.name,
            )
            .join(MibModule, MibModule.id == MibObject.module_id)
            .where(MibObject.oid.is_not(None))
            .where(
                or_(
                    MibObject.name.ilike(like),
                    MibObject.oid.startswith(q.lstrip(".")),
                    MibModule.name.ilike(like),
                )
            )
            .order_by(MibModule.name, MibObject.oid)
            .limit(100)
        )
    ).all()
    return resolved, list(rows)


@pages.get("/")
async def index_page(request: Request, db: DB, info: Viewer, q: str = "") -> Response:
    q = q.strip()[:200]
    resolved, rows = await _search(db, q) if q else (None, [])
    counts = dict(
        (await db.execute(select(MibModule.origin, func.count()).group_by(MibModule.origin))).all()
    )
    objects = (await db.execute(select(func.count()).select_from(MibObject))).scalar_one()
    pending = (
        await db.execute(
            select(func.count())
            .select_from(MibSource)
            .where(MibSource.status.in_(("failed", "missing", "pending")))
        )
    ).scalar_one()
    return render(
        request,
        "mibdb/index.html",
        info,
        q=q,
        resolved=resolved,
        rows=rows,
        counts=counts,
        objects=objects,
        pending=pending,
        can_import=_can_import(request, info),
    )


@pages.get("/objects/{object_id}")
async def object_page(request: Request, db: DB, info: Viewer, object_id: int) -> Response:
    obj = await db.get(MibObject, object_id)
    if obj is None:
        raise HTTPException(404, "Objeto no encontrado.")
    module = await db.get(MibModule, obj.module_id)
    resolved = None
    if obj.oid:
        index = await get_index(db)
        resolved = index.resolve(obj.oid).as_dict()
    children: list[Any] = []
    if obj.oid:
        rows = await db.execute(
            select(MibObject.id, MibObject.name, MibObject.oid, MibObject.nodetype)
            .where(MibObject.module_id == obj.module_id, MibObject.oid.startswith(obj.oid + "."))
            .order_by(MibObject.oid)
            .limit(200)
        )
        children = list(rows.all())
    return render(
        request,
        "mibdb/object.html",
        info,
        obj=obj,
        module=module,
        resolved=resolved,
        children=children,
    )


@pages.get("/notifications/{notification_id}")
async def notification_page(
    request: Request, db: DB, info: Viewer, notification_id: int
) -> Response:
    found = await db.get(MibNotification, notification_id)
    if found is None:
        raise HTTPException(404, "Notificación no encontrada.")
    module = await db.get(MibModule, found.module_id)
    index = await get_index(db)
    variables: list[dict[str, Any]] = []
    for name in found.objects:
        try:
            variables.append({"name": name, "node": index.lookup(name)})
        except ResolveError:
            variables.append({"name": name, "node": None})
    return render(
        request,
        "mibdb/notification.html",
        info,
        notification=found,
        module=module,
        variables=variables,
    )


@pages.get("/modules")
async def modules_page(request: Request, db: DB, info: Viewer, status: str = "") -> Response:
    stmt = select(MibModule).order_by(MibModule.name)
    if status in ("compiled", "partial"):
        stmt = stmt.where(MibModule.status == status)
    modules = list((await db.execute(stmt)).scalars())
    problems = list(
        (
            await db.execute(
                select(MibSource)
                .where(MibSource.status.in_(("failed", "missing", "partial", "pending")))
                .order_by(MibSource.status, MibSource.module_name)
            )
        ).scalars()
    )
    return render(
        request, "mibdb/modules.html", info, modules=modules, problems=problems, status=status
    )


@pages.get("/modules/{module_id}")
async def module_page(request: Request, db: DB, info: Viewer, module_id: int) -> Response:
    module = await db.get(MibModule, module_id)
    if module is None:
        raise HTTPException(404, "Módulo no encontrado.")
    objects = (
        await db.execute(
            select(
                MibObject.id,
                MibObject.name,
                MibObject.oid,
                MibObject.kind,
                MibObject.nodetype,
                MibObject.syntax_type,
                MibObject.access,
            )
            .where(MibObject.module_id == module_id)
            .order_by(MibObject.oid.nulls_last(), MibObject.name)
            .limit(5000)
        )
    ).all()
    notifications = (
        await db.execute(
            select(
                MibNotification.name,
                MibNotification.oid,
                MibNotification.objects,
                MibNotification.id,
            )
            .where(MibNotification.module_id == module_id)
            .order_by(MibNotification.oid)
        )
    ).all()
    source = (
        await db.execute(select(MibSource).where(MibSource.module_name == module.name))
    ).scalar_one_or_none()
    return render(
        request,
        "mibdb/module.html",
        info,
        module=module,
        objects=objects,
        notifications=notifications,
        source=source,
    )


# --- import (admin) ------------------------------------------------------------------------


async def _imports_page(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: Any
) -> Response:
    settings = _settings()
    imports = list(
        (await db.execute(select(MibImport).order_by(MibImport.id.desc()).limit(50))).scalars()
    )
    return render(
        request,
        "mibdb/imports.html",
        info,
        imports=imports,
        folders=list_folders(Path(settings.import_dir)),
        import_dir=settings.import_dir,
        max_mb=settings.max_upload_mb,
        status_code=status_code,
        **ctx,
    )


@pages.get("/imports")
async def imports_page(request: Request, db: DB, info: Importer) -> Response:
    return await _imports_page(request, db, info, queued=request.query_params.get("queued"))


@pages.get("/imports/{imp_id}")
async def import_detail(request: Request, db: DB, info: Importer, imp_id: int) -> Response:
    imp = await db.get(MibImport, imp_id)
    if imp is None:
        raise HTTPException(404, "Importación no encontrada.")
    return render(request, "mibdb/import.html", info, imp=imp)


@pages.post("/imports/upload", dependencies=[CSRF])
async def import_upload(
    request: Request, db: DB, info: Importer, files: Annotated[list[UploadFile], File()]
) -> Response:
    max_bytes = _settings().max_upload_mb * CHUNK
    collected: list[tuple[str, bytes]] = []
    total = 0
    for f in files:
        data = bytearray()
        while chunk := await f.read(CHUNK):
            data += chunk
            total += len(chunk)
            if total > max_bytes:
                return await _imports_page(
                    request,
                    db,
                    info,
                    status_code=413,
                    error=f"Supera el máximo de {max_bytes // CHUNK} MB.",
                )
        collected.append((f.filename or "mib", bytes(data)))
    try:
        async with db.begin_nested():
            imp = await queue_upload(db, collected, info.user.id)
    except MibImportError as exc:
        return await _imports_page(request, db, info, error=str(exc), status_code=400)
    await audit_action(
        request,
        db,
        "mib.import",
        object_type="mib_import",
        object_id=imp.id,
        summary=f"Importación de MIBs ({imp.kind}): {imp.label}",
        after={"kind": imp.kind, "label": imp.label, "bytes": total},
    )
    await notify(db, CHANNEL, str(imp.id))
    await db.commit()
    return RedirectResponse(f"/m/mibdb/imports/{imp.id}", status_code=303)


@pages.post("/imports/folder", dependencies=[CSRF])
async def import_folder(
    request: Request, db: DB, info: Importer, folder: Annotated[str, Form()]
) -> Response:
    try:
        async with db.begin_nested():
            imp = await queue_folder(db, Path(_settings().import_dir), folder, info.user.id)
    except MibImportError as exc:
        return await _imports_page(request, db, info, error=str(exc), status_code=400)
    await audit_action(
        request,
        db,
        "mib.import",
        object_type="mib_import",
        object_id=imp.id,
        summary=f"Importación de MIBs desde la carpeta {imp.label}",
        after={"kind": "folder", "label": imp.label},
    )
    await notify(db, CHANNEL, str(imp.id))
    await db.commit()
    return RedirectResponse(f"/m/mibdb/imports/{imp.id}", status_code=303)


# --- API -----------------------------------------------------------------------------------


@api.get("/resolve")
async def resolve_api(
    db: DB,
    _info: Viewer,
    oid: Annotated[str, Query(max_length=600)] = "",
    name: Annotated[str, Query(max_length=300)] = "",
) -> dict[str, Any]:
    """``?oid=1.3.6.1.2.1.2.2.1.2.3`` or ``?name=IF-MIB::ifDescr.3`` (longest-prefix resolution)."""
    if bool(oid) == bool(name):
        raise HTTPException(400, "Indique oid o name.")
    index = await get_index(db)
    try:
        target = oid or index.to_oid(name)
        return index.resolve(target).as_dict()
    except ResolveError as exc:
        raise HTTPException(404, str(exc)) from None


class BatchRequest(BaseModel):
    oids: list[str] = Field(max_length=2000)


@api.post("/resolve")
async def resolve_batch(db: DB, _info: Viewer, body: BatchRequest) -> dict[str, Any]:
    index = await get_index(db)
    out: dict[str, Any] = {}
    for oid in body.oids:
        try:
            out[oid] = index.resolve(oid).as_dict()
        except ResolveError as exc:
            out[oid] = {"error": str(exc)}
    return {"results": out}


@api.get("/imports/{imp_id}")
async def import_status(db: DB, _info: Importer, imp_id: int) -> dict[str, Any]:
    imp = await db.get(MibImport, imp_id)
    if imp is None:
        raise HTTPException(404, "Importación no encontrada.")
    return {
        "id": imp.id,
        "kind": imp.kind,
        "label": imp.label,
        "status": imp.status,
        "error": imp.error,
        "summary": imp.summary,
    }
