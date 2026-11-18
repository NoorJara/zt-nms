"""Operational events: «Ver todos los eventos» (paginated, filtered by node, type and date) and the
detail of one event (ADR-064). The detail shows what the event kept in its own record (``data``), so
it stays readable for old events and after the node was deleted; where it links to the current
catalog or batch it says that this is the current state, not the state at the time of the event."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import cast, func, or_, select
from sqlalchemy.dialects.postgresql import TEXT

from ztnms.core import auth
from ztnms.core.audit import scrub
from ztnms.core.events import KINDS, event_ident
from ztnms.core.models import Event, Node, Site
from ztnms.core.names import tidy_message
from ztnms.web.app import render
from ztnms.web.deps import DB, get_state, require_permission

router = APIRouter(prefix="/events")
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.view"))]
PER_PAGE = 50
STATUS_LABELS = {"up": "UP", "down": "DOWN", "warning": "WARNING", "unmonitored": "sin monitorear"}


def _day(value: str) -> datetime | None:
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        return None


def _filtered(stmt: Any, node: str, kind: str, since: str, until: str) -> Any:
    text = node.strip()
    if text:
        like = f"%{text}%"
        stmt = stmt.where(
            or_(
                cast(Node.mgmt_ip, TEXT).like(like),
                Node.sys_name.ilike(like),
                Node.display_name.ilike(like),
                Event.message.ilike(like),  # an event of a deleted node still names it...
                cast(Event.data["node"], TEXT).ilike(like),  # ...and keeps its IP and name
            )
        )
    if kind:
        stmt = stmt.where(Event.kind == kind)
    if (start := _day(since)) is not None:
        stmt = stmt.where(Event.at >= start)
    if (end := _day(until)) is not None:
        stmt = stmt.where(Event.at < end + timedelta(days=1))
    return stmt


@router.get("")
async def events_list(
    request: Request,
    db: DB,
    info: Viewer,
    node: str = "",
    kind: str = "",
    since: str = "",
    until: str = "",
    page: int = 1,
) -> Response:
    page = max(1, page)
    base = _filtered(
        select(Event, Node).outerjoin(Node, Node.id == Event.node_id), node, kind, since, until
    )
    total = int(
        (
            await db.execute(
                select(func.count()).select_from(base.with_only_columns(Event.id).subquery())
            )
        ).scalar_one()
    )
    rows = (
        await db.execute(
            base.order_by(Event.at.desc(), Event.id.desc())
            .limit(PER_PAGE)
            .offset((page - 1) * PER_PAGE)
        )
    ).all()
    kinds = [k for (k,) in (await db.execute(select(Event.kind).distinct().order_by(Event.kind)))]
    return render(
        request,
        "events/list.html",
        info,
        rows=[(e, event_ident(e, n), tidy_message(e.message, _node_name(e, n))) for e, n in rows],
        total=total,
        page=page,
        pages=max(1, (total + PER_PAGE - 1) // PER_PAGE),
        kinds=kinds,
        kind_labels=KINDS,
        flt={"node": node, "kind": kind, "since": since, "until": until},
    )


def _node_name(event: Event, node: Node | None) -> str | None:
    """The name the user may see: the live node's label, else what the event itself kept."""
    if node is not None:
        return node.label
    ref = (event.data or {}).get("node")
    if isinstance(ref, dict):
        return str(ref.get("name") or ref.get("ip") or "") or None
    return None


@router.get("/{event_id}")
async def event_detail(request: Request, db: DB, info: Viewer, event_id: int) -> Response:
    event = await db.get(Event, event_id)
    if event is None:
        raise HTTPException(404, "Evento no encontrado.")
    node = await db.get(Node, event.node_id) if event.node_id else None
    site = await db.get(Site, node.site_id) if node is not None else None
    data = scrub(event.data or {})  # never a secret, whatever a writer put in
    ref = data.get("node") if isinstance(data.get("node"), dict) else None
    batch = (node.attrs or {}).get("import_batch") if node is not None else None
    return render(
        request,
        "events/detail.html",
        info,
        event=event,
        data=data,
        ref=ref,
        node=node,
        site=site,
        node_name=_node_name(event, node),
        ident=event_ident(event, node),
        message=tidy_message(event.message, _node_name(event, node)),
        batch=batch,
        kind_label=KINDS.get(event.kind, event.kind),
        status_labels=STATUS_LABELS,
        discovery_on="discovery" in get_state(request).modules.names,
    )
