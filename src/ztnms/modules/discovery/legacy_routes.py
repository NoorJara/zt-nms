"""Read-only import preview for saved monitoring-system exports."""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from ztnms.core import auth
from ztnms.core.models import LegacyHost, LegacyImport, LegacyItem, Node, Site
from ztnms.core.roles import UserRole
from ztnms.modules.discovery import legacy_api, legacy_import, legacy_sync
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Adder = Annotated[auth.SessionInfo, Depends(require_permission("discovery.add_node"))]
Fetcher = Annotated[auth.SessionInfo, Depends(require_permission("discovery.legacy_fetch"))]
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


def _can_fetch(request: Request, info: auth.SessionInfo) -> bool:
    needed = get_state(request).permissions.get("discovery.legacy_fetch")
    return needed is not None and UserRole(info.user.role).at_least(needed)


@pages.get("/legacy")
async def page(request: Request, info: Adder) -> Response:
    return render(request, "discovery/legacy.html", info, can_fetch=_can_fetch(request, info))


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


# --- Save, equivalence and activation (M14 migration mode) ----------------------------------------

STATE_LABELS = {
    "pending": "Pendiente",
    "matched": "Equivalente encontrado",
    "activated": "Activado",
    "already": "Ya se monitoreaba",
    "no_node": "El equipo no existe",
    "no_match": "El equipo no expone ese OID",
    "ambiguous": "Varios equivalentes",
    "unsupported": "Sin OID SNMP",
    "rejected": "Equipo no aceptado",
}


async def _save(
    request: Request, db: AsyncSession, info: auth.SessionInfo, source: str, site: str,
    payload: Any, *, origin: str,
) -> Response:  # fmt: skip
    try:
        plan = await _plan(db, source, site, payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    rows, _ = legacy_import.parse(source, payload)
    site_id = await db.scalar(select(Site.id).where(Site.nemonico == plan["site"]))
    imp = await legacy_sync.persist(db, source, site_id, rows, info.user.username, origin=origin)
    await audit_action(
        request, db, "legacy.save", object_type="legacy_import", object_id=imp.id,
        summary=f"Importación desde {source} guardada ({len(rows)} equipos)",
        after={"source": source, "origin": origin, "hosts": len(rows)},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"/m/discovery/legacy/{imp.id}", status_code=303)


@pages.post("/legacy/save", dependencies=[CSRF])
async def save_page(request: Request, db: DB, info: Adder) -> Response:
    form = await request.form()
    file = form.get("file")
    if not isinstance(file, UploadFile) or not file.filename:
        raise HTTPException(422, "Cargue el archivo JSON guardado.")
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "El JSON supera 512 KiB.")
    try:
        document = json.loads(raw)
    except (ValueError, RecursionError):
        raise HTTPException(422, "El JSON es inválido.") from None
    return await _save(
        request, db, info, str(form.get("source", "")), str(form.get("site", "")), document,
        origin="file",
    )  # fmt: skip


@pages.get("/legacy/{import_id}")
async def run_page(request: Request, db: DB, info: Adder, import_id: int) -> Response:
    imp = await db.get(LegacyImport, import_id)
    if imp is None:
        raise HTTPException(404, "Importación no encontrada.")
    hosts = list(
        await db.scalars(
            select(LegacyHost).where(LegacyHost.import_id == imp.id).order_by(LegacyHost.id)
        )
    )
    items: dict[int, list[LegacyItem]] = {}
    for item in await db.scalars(
        select(LegacyItem)
        .join(LegacyHost)
        .where(LegacyHost.import_id == imp.id)
        .order_by(LegacyItem.id)
    ):
        items.setdefault(item.host_id, []).append(item)
    return render(
        request, "discovery/legacy_run.html", info, imp=imp, hosts=hosts, items=items,
        counts=await legacy_sync.counts(db, imp), labels=STATE_LABELS,
    )  # fmt: skip


@pages.post("/legacy/{import_id}/refresh", dependencies=[CSRF])
async def refresh(request: Request, db: DB, info: Adder, import_id: int) -> Response:
    imp = await db.get(LegacyImport, import_id)
    if imp is None:
        raise HTTPException(404, "Importación no encontrada.")
    result = await legacy_sync.plan(db, imp)
    await audit_action(
        request, db, "legacy.refresh", object_type="legacy_import", object_id=imp.id,
        summary="Equivalencias recalculadas", after=result,
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"/m/discovery/legacy/{imp.id}", status_code=303)


@pages.post("/legacy/{import_id}/apply", dependencies=[CSRF])
async def apply_page(request: Request, db: DB, info: Adder, import_id: int) -> Response:
    imp = await db.get(LegacyImport, import_id)
    if imp is None:
        raise HTTPException(404, "Importación no encontrada.")
    done = await legacy_sync.apply(db, imp, info.user.username)
    await audit_action(
        request, db, "legacy.apply", object_type="legacy_import", object_id=imp.id,
        summary=f"Monitoreo equivalente activado ({done.get('activated', 0)} ítems)",
        after={**done, "source": imp.source},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"/m/discovery/legacy/{imp.id}", status_code=303)


@api.post("/legacy-fetch", dependencies=[CSRF])
async def fetch_api(
    request: Request, db: DB, info: Fetcher,
    source: Annotated[str, Form(max_length=10)],
    site: Annotated[str, Form(max_length=20)],
    url: Annotated[str, Form(max_length=300)],
    token: Annotated[str, Form(max_length=400)],
) -> Response:  # fmt: skip
    """Read the inventory of a live Zabbix or PRTG and save it as an import. The token is used for
    the request only: not stored, logged or audited."""
    try:
        if source == "zabbix":
            payload = await legacy_api.fetch_zabbix(url, token)
        elif source == "prtg":
            payload = await legacy_api.fetch_prtg(url, token)
        else:
            raise HTTPException(422, "Origen de importación no admitido.")
    except legacy_api.LegacyApiError as exc:
        raise HTTPException(502, f"No se pudo leer el origen: {exc}.") from None
    return await _save(request, db, info, source, site, payload, origin="api")
