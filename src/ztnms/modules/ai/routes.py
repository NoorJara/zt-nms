"""No arbitrary tool execution. This UI exposes only bounded, audited read helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import auth, doc_search
from ztnms.core.models import Node
from ztnms.core.roles import UserRole
from ztnms.modules.ai import assistant, evidence, home, series_choice, tools
from ztnms.web.app import render
from ztnms.web.deps import DB, get_state, require_permission

Reader = Annotated[auth.SessionInfo, Depends(require_permission("ai.view"))]
pages = APIRouter()
api = APIRouter()
pages.include_router(assistant.pages)
api.include_router(assistant.api)
pages.include_router(home.pages)
api.include_router(home.api)


def _permit(request: Request, info: auth.SessionInfo, permission: str) -> None:
    allowed = get_state(request).permissions.get(permission)
    if allowed is None or not UserRole(info.user.role).at_least(allowed):
        raise HTTPException(403, "Permiso insuficiente para esta fuente.")


async def _anomaly(db: AsyncSession, item_id: int) -> dict[str, Any]:
    result = await tools.anomaly_for_item(db, item_id)
    if not result:
        raise HTTPException(404, "El ítem activo no existe.")
    return result


async def _retrieve(db: AsyncSession, question: str) -> dict[str, Any]:
    hits, _ = await doc_search.search(db, question, doc_search.SearchFilter(), limit=3)
    return {
        "state": "cited" if hits else "insufficient",
        "method": "extractive",
        "citations": [
            {
                "title": hit.title, "page": hit.page_no, "label": hit.label,
                "quote": "".join(part for part, _ in hit.segments),
                "href": f"/documents/{hit.document_id}/pages/{hit.page_no}", "ocr": hit.ocr,
            }
            for hit in hits
        ],
    }  # fmt: skip


@pages.get("/")
async def page(
    request: Request,
    db: DB,
    info: Reader,
    q: Annotated[str, Query(max_length=300)] = "",
    item: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
    origen: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    role = UserRole(info.user.role)
    permissions = get_state(request).permissions
    inv = permissions.get("core.inventory.view")
    docs = permissions.get("core.documents.view")
    can_read_nodes = inv is not None and role.at_least(inv)
    can_read_docs = docs is not None and role.at_least(docs)
    if item is not None:
        _permit(request, info, "core.inventory.view")
    if q.strip():
        _permit(request, info, "core.documents.view")
    anomaly = await _anomaly(db, item) if item else None
    chosen = await db.get(Node, anomaly["node_id"]) if anomaly else None
    if chosen is not None:  # a linked series opens the list it belongs to
        origen = series_choice.INTERNAL if chosen.origin == "internal" else series_choice.NETWORK
    elif origen != series_choice.INTERNAL:
        origen = series_choice.NETWORK
    options: list[series_choice.Choice] = []
    total, inactive = 0, 0
    if can_read_nodes:
        options, total = await series_choice.choices(db, origen, datetime.now(UTC))
        inactive = await series_choice.inactive_count(db, origen)
    citations = await _retrieve(db, q.strip()) if q.strip() else None
    return render(
        request, "ai/index.html", info, options=options, total=total, inactive=inactive,
        origen=origen, item=item, q=q, anomaly=anomaly, citations=citations,
        can_read_docs=can_read_docs, chosen=chosen,
        name=series_choice.metric_name(anomaly["metric"]) if anomaly else "",
        needed=evidence.MIN_BASELINE, window=evidence.MAX_BASELINE, sigmas=evidence.SIGMAS,
        hourly=evidence.SEASON_MIN_PER_HOUR,
    )  # fmt: skip


@api.get("/anomaly/{item_id}")
async def anomaly_api(
    item_id: Annotated[int, Path(ge=1, le=2147483647)],
    request: Request,
    db: DB,
    info: Reader,
) -> dict[str, Any]:
    _permit(request, info, "core.inventory.view")
    return await _anomaly(db, item_id)


@api.get("/citations")
async def citations_api(
    request: Request, db: DB, info: Reader, q: Annotated[str, Query(min_length=1, max_length=300)]
) -> dict[str, Any]:
    _permit(request, info, "core.documents.view")
    return await _retrieve(db, q.strip())
