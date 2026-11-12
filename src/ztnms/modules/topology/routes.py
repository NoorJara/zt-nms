"""Pages and API of the ``topology`` module: LLDP neighbours (found by CLI, ADR-033)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import aliased

from ztnms.core import auth, pipeline
from ztnms.core.models import LldpNeighbor, Node, Site
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Reader = Annotated[auth.SessionInfo, Depends(require_permission("topology.view"))]
Refresher = Annotated[auth.SessionInfo, Depends(require_permission("topology.refresh"))]

pages = APIRouter()
api = APIRouter()


async def neighbours(
    db: DB, *, node_id: int | None = None, site: str | None = None, state: str | None = None
) -> list[dict[str, Any]]:
    local, remote = aliased(Node), aliased(Node)
    stmt = (
        select(LldpNeighbor, local, remote, Site.name)
        .join(local, local.id == LldpNeighbor.node_id)
        .join(Site, Site.id == local.site_id)
        .outerjoin(remote, remote.id == LldpNeighbor.remote_node_id)
        .order_by(Site.name, local.sys_name, LldpNeighbor.local_if)
    )
    if node_id is not None:
        stmt = stmt.where(
            (LldpNeighbor.node_id == node_id) | (LldpNeighbor.remote_node_id == node_id)
        )
    if site:
        stmt = stmt.where(Site.name == site)
    if state:
        stmt = stmt.where(LldpNeighbor.state == state)
    out = []
    for n, lnode, rnode, site_name in (await db.execute(stmt)).all():
        out.append(
            {
                "id": n.id,
                "site": site_name,
                "node_id": lnode.id,
                "node": lnode.sys_name or str(lnode.mgmt_ip),
                "local_if": n.local_if,
                "remote_node_id": rnode.id if rnode else None,
                "remote_node": (rnode.sys_name or str(rnode.mgmt_ip)) if rnode else None,
                "remote_sys_name": n.remote_sys_name,
                "remote_if": n.remote_if,
                "remote_port_desc": n.remote_port_desc,
                "chassis_id": n.remote_chassis_id,
                "remote_mgmt_ip": str(n.remote_mgmt_ip) if n.remote_mgmt_ip else None,
                "state": n.state,
                "last_seen_at": n.last_seen_at.isoformat(),
            }
        )
    return out


@pages.get("/")
async def list_page(
    request: Request,
    db: DB,
    info: Reader,
    site: str | None = None,
    state: str | None = None,
    node_id: int | None = None,
) -> Response:
    rows = await neighbours(db, node_id=node_id, site=site or None, state=state or None)
    sites = [s for (s,) in (await db.execute(select(Site.name).order_by(Site.name))).all()]
    return render(
        request,
        "topology/neighbours.html",
        info,
        rows=rows,
        sites=sites,
        site=site or "",
        state=state or "",
        node_id=node_id,
    )


@pages.post("/nodes/{node_id}/refresh", dependencies=[CSRF])
async def refresh(request: Request, db: DB, info: Refresher, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    queued = await pipeline.enqueue(
        db, node.id, get_state(request).modules.pipeline_stages, only=["lldp"]
    )
    await audit_action(
        request,
        db,
        "topology.refresh",
        object_type="node",
        object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: refresco LLDP en cola ({', '.join(queued)})",
    )
    await db.commit()
    return RedirectResponse(f"/m/topology/?node_id={node.id}&queued=1", status_code=303)


@api.get("/lldp")
async def lldp_api(
    db: DB,
    _info: Reader,
    site: str | None = None,
    node_id: int | None = None,
    state: str | None = None,
) -> dict[str, Any]:
    return {"neighbours": await neighbours(db, node_id=node_id, site=site, state=state)}
