"""Pages and API of the ``validators`` module. Read-only: SNMP reads, nothing is stored."""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, or_, select

from ztnms.core import auth
from ztnms.core.models import Node, Site
from ztnms.modules.validators import service
from ztnms.web.app import render
from ztnms.web.deps import DB, get_state, require_permission

Reader = Annotated[auth.SessionInfo, Depends(require_permission("validators.view"))]

pages = APIRouter()
api = APIRouter()


@api.get("/site/{site}")
async def site_api(request: Request, db: DB, _info: Reader, site: str) -> dict[str, Any]:
    """``site`` is the site name (case-insensitive) or its numeric id."""
    try:
        return await service.validate_site(db, get_state(request).settings, site)
    except service.ValidationError as exc:
        raise HTTPException(404, str(exc)) from None


@api.get("/node/{node_id}")
async def node_api(request: Request, db: DB, _info: Reader, node_id: int) -> dict[str, Any]:
    try:
        return await service.validate_node(db, get_state(request).settings, node_id)
    except service.ValidationError as exc:
        raise HTTPException(404, str(exc)) from None


async def _find(db: DB, q: str) -> tuple[str, Any]:
    """('site', name) | ('node', id) | ('choices', {...}) | ('none', None)."""
    q = q.strip()
    site = (
        await db.execute(
            select(Site).where(
                func.lower(Site.name) == q.lower(), Site.attrs["internal"].astext.is_(None)
            )
        )
    ).scalar_one_or_none()
    if site is not None:
        return "site", site.name
    node = (
        (
            await db.execute(
                select(Node).where(
                    Node.origin != "internal",
                    or_(
                        func.lower(Node.sys_name) == q.lower(),
                        func.lower(Node.display_name) == q.lower(),
                        func.text(Node.mgmt_ip) == q,
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    if len(node) == 1:
        return "node", node[0].id
    like = f"%{q}%"
    sites = (
        (
            await db.execute(
                select(Site)
                .where(Site.name.ilike(like), Site.attrs["internal"].astext.is_(None))
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    nodes = (
        (
            await db.execute(
                select(Node)
                .where(
                    Node.origin != "internal",
                    or_(
                        Node.sys_name.ilike(like),
                        Node.display_name.ilike(like),
                        func.text(Node.mgmt_ip).like(like),
                    ),
                )
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    if not sites and not nodes:
        return "none", None
    return "choices", {
        "sites": [s.name for s in sites],
        "nodes": [(n.id, n.label, str(n.mgmt_ip)) for n in nodes],
    }


@pages.get("/")
async def search_page(
    request: Request,
    db: DB,
    info: Reader,
    q: str = "",
    node_id: int | None = None,
    site: str = "",
) -> Response:
    # a choice from the "which one?" list arrives as node_id / site (unambiguous: two nodes can
    # share a sysName); the fragment is then loaded with exactly that parameter
    if node_id is not None:
        load = f"/m/validators/result?node_id={node_id}"
    elif site:
        load = f"/m/validators/result?site={quote(site)}"
    elif q:
        load = f"/m/validators/result?q={quote(q)}"
    else:
        load = ""
    return render(request, "validators/index.html", info, q=q, load=load)


@pages.get("/result")
async def result(
    request: Request,
    db: DB,
    info: Reader,
    q: str = "",
    node_id: int | None = None,
    site: str = "",
) -> Response:
    """HTMX fragment: the validation tree for a site or a node, or the list of matches."""
    settings = get_state(request).settings
    if node_id is not None:
        if await db.get(Node, node_id) is None:
            return render(request, "validators/_result.html", info, kind="none", q=str(node_id))
        data = await service.validate_node(db, settings, node_id)
        return render(request, "validators/_result.html", info, kind="validation", data=data)
    if site:
        data = await service.validate_site(db, settings, site)
        return render(request, "validators/_result.html", info, kind="validation", data=data)
    if not q.strip():
        return render(request, "validators/_result.html", info, kind="empty")
    kind, found = await _find(db, q)
    if kind == "site":
        data = await service.validate_site(db, settings, found)
        return render(request, "validators/_result.html", info, kind="validation", data=data)
    if kind == "node":
        data = await service.validate_node(db, settings, found)
        return render(request, "validators/_result.html", info, kind="validation", data=data)
    return render(request, "validators/_result.html", info, kind=kind, found=found, q=q)
