"""Document pages: list, upload, download, delete."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from ztnms.core import auth, documents
from ztnms.core.logging import get_logger
from ztnms.core.models import AppUser, Document
from ztnms.core.roles import UserRole
from ztnms.web.app import render
from ztnms.web.audit import audit_action, snap_document
from ztnms.web.deps import CSRF, DB, get_state, require_permission

router = APIRouter(prefix="/documents")
log = get_logger("ztnms.documents")
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("core.documents.view"))]
Uploader = Annotated[auth.SessionInfo, Depends(require_permission("core.documents.upload"))]
Deleter = Annotated[auth.SessionInfo, Depends(require_permission("core.documents.delete"))]
CHUNK = 1024 * 1024


async def _page(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: object
) -> Response:
    docs = await documents.list_documents(db)
    uploader_ids = {d.uploaded_by for d in docs if d.uploaded_by}
    names: dict[int, str] = {}
    if uploader_ids:
        rows = await db.execute(
            select(AppUser.id, AppUser.username).where(AppUser.id.in_(uploader_ids))
        )
        names = {row.id: row.username for row in rows}
    perms = get_state(request).permissions
    role = UserRole(info.user.role)
    return render(
        request,
        "documents.html",
        info,
        documents=docs,
        uploaders=names,
        can_upload=role.at_least(perms["core.documents.upload"]),
        can_delete=role.at_least(perms["core.documents.delete"]),
        max_mb=get_state(request).settings.docs_max_mb,
        accept=",".join(sorted(documents.ALLOWED_TYPES)),
        status_code=status_code,
        **ctx,
    )


@router.get("")
async def list_page(request: Request, db: DB, info: Viewer) -> Response:
    return await _page(request, db, info)


@router.post("", dependencies=[CSRF])
async def upload(
    request: Request,
    db: DB,
    info: Uploader,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form()] = "",
    tags: Annotated[str, Form()] = "",
) -> Response:
    max_bytes = get_state(request).settings.docs_max_mb * 1024 * 1024
    data = bytearray()
    while chunk := await file.read(CHUNK):
        data += chunk
        if len(data) > max_bytes:
            return await _page(
                request,
                db,
                info,
                status_code=413,
                error=f"El archivo supera el máximo de {max_bytes // CHUNK} MB.",
            )
    try:
        # Savepoint: a validation error undoes only this insert and does not expire the
        # objects already loaded in the request (the current user).
        async with db.begin_nested():
            doc = await documents.store(
                db,
                filename=file.filename or "documento",
                content=bytes(data),
                title=title,
                tags=tags,
                uploaded_by=info.user.id,
                max_bytes=max_bytes,
            )
    except documents.DocumentError as exc:
        return await _page(request, db, info, error=str(exc), status_code=400)
    await audit_action(
        request,
        db,
        "document.upload",
        object_type="document",
        object_id=doc.id,
        summary=f"Documento «{doc.title}» subido",
        after=snap_document(doc),
    )
    await db.commit()
    log.info("document_uploaded", user_id=info.user.id, document_id=doc.id, size=doc.size_bytes)
    return await _page(request, db, info, message=f"Documento «{doc.title}» guardado.")


@router.get("/{doc_id}/download")
async def download(db: DB, info: Viewer, doc_id: int) -> Response:
    found = await documents.get_content(db, doc_id)
    if found is None:
        raise HTTPException(404, "Documento no encontrado.")
    doc, content = found
    log.info("document_downloaded", user_id=info.user.id, document_id=doc.id)
    ascii_name = doc.filename.encode("ascii", "replace").decode().replace('"', "")
    return Response(
        content,
        media_type=doc.content_type,
        headers={
            # Always a download, never rendered inline (uploaded HTML must not run in our origin).
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(doc.filename)}"
            ),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{doc_id}/delete", dependencies=[CSRF])
async def delete(request: Request, db: DB, info: Deleter, doc_id: int) -> Response:
    doc = await db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "Documento no encontrado.")
    await audit_action(
        request,
        db,
        "document.delete",
        object_type="document",
        object_id=doc.id,
        summary=f"Documento «{doc.title}» eliminado",
        before=snap_document(doc),
    )
    await db.delete(doc)
    await db.commit()
    log.info("document_deleted", user_id=info.user.id, document_id=doc_id)
    return RedirectResponse("/documents", status_code=303)
