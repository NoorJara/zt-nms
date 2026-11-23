"""No arbitrary tool execution. This UI exposes only bounded, audited read helpers."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import auth, doc_search
from ztnms.core.models import CatalogItem, MonitoredItem, Node
from ztnms.core.roles import UserRole
from ztnms.modules.ai import evidence
from ztnms.web.app import render
from ztnms.web.deps import DB, get_state, require_permission

Reader = Annotated[auth.SessionInfo, Depends(require_permission("ai.view"))]
pages = APIRouter()
api = APIRouter()


def _permit(request: Request, info: auth.SessionInfo, permission: str) -> None:
    allowed = get_state(request).permissions.get(permission)
    if allowed is None or not UserRole(info.user.role).at_least(allowed):
        raise HTTPException(403, "Permiso insuficiente para esta fuente.")


def _items() -> Any:
    return (
        select(
            CatalogItem.id, CatalogItem.metric_key, CatalogItem.value_type, CatalogItem.unit,
            Node.id.label("node_id"), Node.mgmt_ip, Node.display_name, Node.sys_name,
            MonitoredItem.interval_s, MonitoredItem.last_error,
        )
        .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .join(Node, Node.id == CatalogItem.node_id)
        .where(MonitoredItem.enabled, CatalogItem.gone_at.is_(None))
    )  # fmt: skip


async def _anomaly(db: AsyncSession, item_id: int) -> dict[str, Any]:
    target = (await db.execute(_items().where(CatalogItem.id == item_id))).one_or_none()
    if target is None:
        raise HTTPException(404, "El ítem activo no existe.")
    base = {"item_id": item_id, "metric": target.metric_key, "unit": target.unit,
            "node_id": target.node_id, "window_hours": 24}  # fmt: skip
    if target.value_type != "gauge":
        return {**base, "state": "insufficient", "reason": "Se necesita una serie gauge numérica."}
    now = datetime.now(UTC)
    rows = (
        await db.execute(
            text("""
                SELECT time, value FROM sample
                WHERE item_id = :item AND time BETWEEN :start AND :end
                ORDER BY time DESC LIMIT :limit
            """),
            {
                "item": item_id,
                "start": now - timedelta(hours=24),
                "end": now,
                "limit": evidence.MAX_BASELINE + 1,
            },
        )
    ).all()
    last = rows[0] if rows else None
    if last and (target.last_error or now - last.time > timedelta(seconds=3 * target.interval_s)):
        return {
            **base, "state": "insufficient", "at": last.time.isoformat(),
            "reason": "La última muestra es antigua o hay un error de lectura posterior.",
        }  # fmt: skip
    check = evidence.detect(last.value if last else None, [r.value for r in reversed(rows[1:])])
    return {**base, **asdict(check), "at": last.time.isoformat() if last else None,
            "baseline_start": rows[-1].time.isoformat() if len(rows) > 1 else None,
            "baseline_end": rows[1].time.isoformat() if len(rows) > 1 else None,
            "threshold_sigma": evidence.SIGMAS}  # fmt: skip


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
    options = (
        (await db.execute(_items().where(CatalogItem.value_type == "gauge")
                          .order_by(Node.id, CatalogItem.id).limit(100))).all()
        if can_read_nodes else []
    )  # fmt: skip
    anomaly = await _anomaly(db, item) if item else None
    citations = await _retrieve(db, q.strip()) if q.strip() else None
    return render(
        request, "ai/index.html", info, options=options, item=item, q=q,
        anomaly=anomaly, citations=citations, can_read_docs=can_read_docs,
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
