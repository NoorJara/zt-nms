"""Interfaces of all nodes: the page behind the home counters (Total / Activas / Con errores /
Potencias degradadas) and the HTMX table fragment they load."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response

from ztnms.core import auth, dashboard, node_interfaces
from ztnms.web.app import render
from ztnms.web.deps import DB, require_permission

router = APIRouter(prefix="/inventory/interfaces")
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.view"))]


async def _ctx(db: DB, filter_: str, page: int) -> dict[str, Any]:
    flt = node_interfaces.normalize_filter(filter_)
    return {
        "iffilter": flt,
        "page": await node_interfaces.global_page(db, flt, page=page),
        "interfaces": await dashboard.interface_counts(db),
    }


@router.get("")
async def interfaces_page(
    request: Request, db: DB, info: Viewer, filter: str = "", page: int = 1
) -> Response:
    return render(request, "interfaces.html", info, **await _ctx(db, filter, page))


@router.get("/table")
async def interfaces_table(
    request: Request, db: DB, info: Viewer, filter: str = "", page: int = 1
) -> Response:
    """Table of the chosen filter + the counters (same numbers, new highlight) out of band."""
    return render(request, "_if_global_fragment.html", info, **await _ctx(db, filter, page))
