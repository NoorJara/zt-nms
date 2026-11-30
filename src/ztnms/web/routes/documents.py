"""Document pages: list, upload (with applicability metadata), detail, page text, download,
reprocess, delete. Text extraction runs in the worker (``core.doc_index``)."""

from __future__ import annotations

import re
from typing import Annotated
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select, update

from ztnms.core import audit, auth, doc_search, documents
from ztnms.core.bus import notify
from ztnms.core.doc_index import CHANNEL, ts_config_for
from ztnms.core.logging import get_logger
from ztnms.core.models import AppUser, Document, DocumentPage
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
        doc_types=documents.DOC_TYPES,
        languages=documents.LANGUAGES,
        suggest=await documents.suggestions(db),
        status_code=status_code,
        **ctx,
    )


@router.get("/search")
async def search_page(
    request: Request, db: DB, info: Viewer, q: str = "", page: int = 1
) -> Response:
    f = doc_search.SearchFilter.from_params(dict(request.query_params))
    hits, total = await doc_search.search(db, q, f, page=page) if q.strip() else ([], 0)
    applicable = await doc_search.documents_for(db, f) if not q.strip() and f.as_params() else []
    pending = (
        await db.execute(
            select(func.count())
            .select_from(Document)
            .where(Document.extract_status.in_(("pending", "processing")))
        )
    ).scalar_one()
    return render(
        request,
        "documents_search.html",
        info,
        q=q.strip()[:300],
        f=f,
        hits=hits,
        total=total,
        page=max(page, 1),
        pages=max(1, (total + doc_search.PAGE_SIZE - 1) // doc_search.PAGE_SIZE),
        query=urlencode({"q": q.strip()[:300], **f.as_params()}),
        doc_types=documents.DOC_TYPES,
        languages=documents.LANGUAGES,
        suggest=await documents.suggestions(db),
        pending=pending,
        applicable=applicable,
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
    vendor: Annotated[str, Form()] = "",
    family: Annotated[str, Form()] = "",
    model: Annotated[str, Form()] = "",
    sw_version: Annotated[str, Form()] = "",
    doc_type: Annotated[str, Form()] = "other",
    language: Annotated[str, Form()] = "auto",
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
                metadata={
                    "vendor": vendor,
                    "family": family,
                    "model": model,
                    "sw_version": sw_version,
                    "doc_type": doc_type,
                    "language": language,
                },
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
    await notify(db, CHANNEL, str(doc.id))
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


async def _get(db: DB, doc_id: int) -> Document:
    doc = await db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "Documento no encontrado.")
    return doc


async def _detail(
    request: Request, db: DB, info: auth.SessionInfo, doc: Document, **ctx: object
) -> Response:
    perms = get_state(request).permissions
    role = UserRole(info.user.role)
    pages = (
        await db.execute(
            select(DocumentPage.page_no, DocumentPage.label, DocumentPage.ocr,
                   func.left(DocumentPage.text, 160), DocumentPage.title)
            .where(DocumentPage.document_id == doc.id)
            .order_by(DocumentPage.page_no)
            .limit(2000)
        )
    ).all()  # fmt: skip
    return render(
        request,
        "document.html",
        info,
        doc=doc,
        pages=pages,
        doc_types=documents.DOC_TYPES,
        languages=documents.LANGUAGES,
        suggest=await documents.suggestions(db),
        can_edit=role.at_least(perms["core.documents.upload"]),
        status_code=int(str(ctx.pop("status_code", 200))),
        **ctx,
    )


@router.get("/{doc_id}")
async def detail(request: Request, db: DB, info: Viewer, doc_id: int) -> Response:
    return await _detail(request, db, info, await _get(db, doc_id))


@router.post("/{doc_id}/metadata", dependencies=[CSRF])
async def update_metadata(request: Request, db: DB, info: Uploader, doc_id: int) -> Response:
    doc = await _get(db, doc_id)
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    before = {f: getattr(doc, f) for f in (*documents.META_FIELDS, "title", "tags")}
    try:
        values = documents.clean_metadata(form)
    except documents.DocumentError as exc:
        return await _detail(request, db, info, doc, error=str(exc), status_code=400)
    for key, value in values.items():
        setattr(doc, key, value)
    doc.title = (form.get("title") or doc.title).strip()[:200] or doc.title
    doc.tags = documents.normalize_tags(form.get("tags", ""))
    after = {f: getattr(doc, f) for f in (*documents.META_FIELDS, "title", "tags")}
    if after["language"] != before["language"] and doc.language != "auto":
        await db.execute(
            update(DocumentPage)
            .where(DocumentPage.document_id == doc.id)
            .values(ts_config=ts_config_for(doc.language))
        )
    elif doc.language == "auto" and before["language"] != "auto":
        doc.extract_status = documents.initial_status(doc.filename)  # re-detect the language
        await notify(db, CHANNEL, str(doc.id))
    old, new = audit.changes(before, after)
    await audit_action(
        request,
        db,
        "document.update",
        object_type="document",
        object_id=doc.id,
        summary=f"Metadatos de «{doc.title}» actualizados",
        before=old,
        after=new,
    )
    await db.commit()
    return RedirectResponse(f"/documents/{doc.id}?saved=1", status_code=303)


@router.post("/{doc_id}/reprocess", dependencies=[CSRF])
async def reprocess(request: Request, db: DB, info: Uploader, doc_id: int) -> Response:
    doc = await _get(db, doc_id)
    doc.extract_status = documents.initial_status(doc.filename)
    doc.extract_error = None
    await audit_action(
        request,
        db,
        "document.reprocess",
        object_type="document",
        object_id=doc.id,
        summary=f"Extracción de texto de «{doc.title}» solicitada de nuevo",
    )
    await notify(db, CHANNEL, str(doc.id))
    await db.commit()
    return RedirectResponse(f"/documents/{doc.id}", status_code=303)


# only the two screens that cite a guide, with the context they were showing
_RETURN = re.compile(r"/(?:m/ai/assistant)?(?:\?[A-Za-z0-9_=&%-]{0,120})?(?:#home-chat)?\Z")


def return_link(value: str) -> dict[str, str] | None:
    """Where a citation came from, so the page can lead back to the same alarm. Anything that is
    not one of those local screens is ignored."""
    if not value or not _RETURN.fullmatch(value):
        return None
    alarm = re.search(r"[?&](?:falla|alerta)=(\d{1,10})(?:&|#|\Z)", value)
    label = f"Volver a la alerta #{alarm[1]}" if alarm else "Volver a la pregunta"
    return {"href": value, "label": label}


@router.get("/{doc_id}/pages/{page_no}")
async def page_text(
    request: Request,
    db: DB,
    info: Viewer,
    doc_id: int,
    page_no: int,
    q: str = "",
    volver: str = "",
) -> Response:
    doc = await _get(db, doc_id)
    page = (
        await db.execute(
            select(DocumentPage).where(
                DocumentPage.document_id == doc_id, DocumentPage.page_no == page_no
            )
        )
    ).scalar_one_or_none()
    if page is None:
        raise HTTPException(404, "Página no encontrada.")
    marked = await doc_search.highlight_page(db, page.id, q) if q.strip() else None
    return render(
        request, "document_page.html", info, doc=doc, page=page, q=q[:200], marked=marked,
        back=return_link(volver),
    )  # fmt: skip


@router.get("/{doc_id}/view")
async def view_pdf(db: DB, info: Viewer, doc_id: int) -> Response:
    """PDF shown inline (the browser viewer opens it at #page=N). Only PDFs: any other type is
    always a download, so uploaded HTML never runs in our origin."""
    found = await documents.get_content(db, doc_id)
    if found is None:
        raise HTTPException(404, "Documento no encontrado.")
    doc, content = found
    if doc.content_type != "application/pdf" or not content.startswith(b"%PDF-"):
        raise HTTPException(404, "Solo los PDF se pueden ver en el navegador.")
    log.info("document_viewed", user_id=info.user.id, document_id=doc.id)
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
