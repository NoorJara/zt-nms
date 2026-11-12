"""Pages of the ``discovery`` module: add a node (with 'test credentials') and re-identify it."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from ztnms.core import auth, pipeline
from ztnms.core import inventory as inv
from ztnms.core.logging import get_logger
from ztnms.core.models import Node, Site, SnmpCredential
from ztnms.web.app import render
from ztnms.web.audit import audit_action, snap_node
from ztnms.web.deps import CSRF, DB, get_state, require_permission

log = get_logger("ztnms.discovery")
Adder = Annotated[auth.SessionInfo, Depends(require_permission("discovery.add_node"))]

pages = APIRouter()


def _opt_int(value: Any) -> int | None:
    return int(value) if value not in (None, "") else None


async def _vendors() -> list[str]:
    from ztnms.modules.discovery.service import catalog

    return sorted({p.vendor for p in catalog().profiles if p.vendor})


async def _form_page(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: Any
) -> Response:
    sites = list((await db.execute(select(Site).order_by(Site.name))).scalars())
    creds = list((await db.execute(select(SnmpCredential).order_by(SnmpCredential.name))).scalars())
    default_id = await inv.get_default_credential_id(db)
    default = next((c for c in creds if c.id == default_id), None)
    return render(
        request,
        "discovery/new_node.html",
        info,
        sites=sites,
        credentials=creds,
        default=default,
        roles=list(inv.NodeRole),
        cli_methods=list(inv.CliMethod),
        vendors=await _vendors(),
        status_code=status_code,
        **ctx,
    )


@pages.get("/nodes/new")
async def new_node(request: Request, db: DB, info: Adder) -> Response:
    return await _form_page(request, db, info, form={})


@pages.post("/nodes/new", dependencies=[CSRF])
async def create_node(request: Request, db: DB, info: Adder) -> Response:
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    try:
        async with db.begin_nested():
            node = await inv.create_node(
                db,
                mgmt_ip=form.get("mgmt_ip", ""),
                site_id=_opt_int(form.get("site_id")) or 0,
                role=inv.NodeRole(form.get("role") or inv.NodeRole.OTHER.value),
                snmp_credential_id=_opt_int(form.get("snmp_credential_id")),
                cli_method=inv.CliMethod(form["cli_method"]) if form.get("cli_method") else None,
                cli_port=_opt_int(form.get("cli_port")),
                hint_vendor=form.get("hint_vendor"),
                hint_model=form.get("hint_model"),
            )
    except (inv.InventoryError, ValueError) as exc:
        return await _form_page(request, db, info, form=form, error=str(exc), status_code=400)
    queued = await pipeline.enqueue(db, node.id, get_state(request).modules.pipeline_stages)
    await audit_action(
        request,
        db,
        "node.create",
        object_type="node",
        object_id=node.id,
        summary=f"Nodo {node.mgmt_ip} agregado (incorporación en cola: {', '.join(queued)})",
        after=snap_node(node),
    )
    await db.commit()
    log.info("node_added", by=info.user.id, node_id=node.id, stages=queued)
    return RedirectResponse(f"/inventory/nodes/{node.id}?added=1", status_code=303)


@pages.post("/nodes/{node_id}/identify", dependencies=[CSRF])
async def reidentify(request: Request, db: DB, info: Adder, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    queued = await pipeline.enqueue(
        db, node.id, get_state(request).modules.pipeline_stages, only=["identify"]
    )
    await audit_action(
        request,
        db,
        "node.identify",
        object_type="node",
        object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: re-identificación en cola ({', '.join(queued)})",
    )
    await db.commit()
    log.info("node_reidentify_queued", by=info.user.id, node_id=node.id)
    return RedirectResponse(f"/inventory/nodes/{node.id}?identified=1", status_code=303)


api = APIRouter()


@api.get("/profiles")
async def profiles(_request: Request, _info: Adder) -> dict[str, Any]:
    """Loaded vendor profiles (from ZTNMS_PROFILES_DIR), with families and validation status."""
    from ztnms.modules.discovery.service import catalog

    cat = catalog()
    return {
        "directory": str(cat.source),
        "profiles": [
            {
                "id": p.id,
                "vendor": p.vendor,
                "os": p.os,
                "families": [
                    {"id": f.id, "label": f.label, "validated": f.validated} for f in p.families
                ],
                "validation_cases": len(p.validation),
            }
            for p in cat.profiles
        ],
    }
