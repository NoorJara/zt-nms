"""Read-only import preview for saved monitoring-system exports."""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from ztnms.core import auth
from ztnms.core.models import Node, Site
from ztnms.modules.discovery import legacy_import
from ztnms.web.app import render
from ztnms.web.deps import CSRF, DB, require_permission

Adder = Annotated[auth.SessionInfo, Depends(require_permission("discovery.add_node"))]
pages = APIRouter()
api = APIRouter()
MAX_BYTES = 512 * 1024
SITE = re.compile(r"[A-Z0-9_-]{1,20}\Z")


async def _plan(db: AsyncSession, source: str, site_code: str, payload: Any) -> dict[str, Any]:
    code = site_code.strip().upper()
    if not SITE.fullmatch(code):
        raise ValueError("Indique el nemónico del sitio de destino.")
    site_id = await db.scalar(select(Site.id).where(Site.nemonico == code))
    if site_id is None:
        raise ValueError("Elija un sitio existente para esta carga.")
    rows, messages = legacy_import.parse(source, payload)
    ips = {row.ip for row in rows if row.ip}
    existing = {
        str(node.mgmt_ip): node
        for node in await db.scalars(select(Node).where(func.host(Node.mgmt_ip).in_(ips)))
    }
    for row in rows:
        node = existing.get(row.ip or "")
        if row.status != "ready" or node is None:
            continue
        if node.site_id == site_id and node.shown_name == row.name:
            row.status, row.reason = "duplicate", "Ya existe con la misma IP, nombre y sitio."
        else:
            row.status, row.reason = "conflict", "La IP pertenece a otro nombre o sitio guardado."
    csv = legacy_import.inventory_csv(rows, code) if any(r.status == "ready" for r in rows) else ""
    return {
        "rows": [asdict(row) for row in rows], "messages": messages, "site": code,
        "csv": csv,
    }  # fmt: skip


async def _parse_body(request: Request) -> Any:
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "El JSON supera 512 KiB.")
        content.extend(chunk)
    try:
        return json.loads(content)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "El JSON es inválido.") from exc


@pages.get("/legacy")
async def page(request: Request, info: Adder) -> Response:
    return render(request, "discovery/legacy.html", info)


@pages.post("/legacy", dependencies=[CSRF])
async def preview(request: Request, db: DB, info: Adder) -> Response:
    form = await request.form()
    source, site = str(form.get("source", "")), str(form.get("site", ""))
    result = None
    error = None
    file = form.get("file")
    try:
        if not isinstance(file, UploadFile) or not file.filename:
            raise ValueError("Cargue el archivo JSON guardado.")
        payload = await file.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise ValueError("El JSON supera 512 KiB.")
        try:
            document = json.loads(payload)
        except (ValueError, RecursionError) as exc:
            raise ValueError("El JSON es inválido.") from exc
        result = await _plan(db, source, site, document)
    except ValueError as exc:
        error = str(exc)
    return render(
        request, "discovery/legacy.html", info, result=result, error=error, source=source, site=site
    )


@api.post("/legacy-preview", dependencies=[CSRF])
async def preview_api(request: Request, db: DB, _info: Adder) -> dict[str, Any]:
    envelope = await _parse_body(request)
    if not isinstance(envelope, dict):
        raise HTTPException(422, "Se esperaba source, site y export en un objeto JSON.")
    try:
        return await _plan(
            db,
            str(envelope.get("source", "")),
            str(envelope.get("site", "")),
            envelope.get("export"),
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
