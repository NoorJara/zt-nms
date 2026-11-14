"""POP map (Inventario > Mapa): POPs as points on Leaflet + OpenStreetMap, by their coordinates
(their own, or the fallback ones inherited from an external source). A POP without coordinates is
listed apart, never left out silently."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select

from ztnms.core import auth, pops
from ztnms.core.models import Site
from ztnms.web.app import render, tile_origin
from ztnms.web.deps import DB, get_state, require_permission

router = APIRouter(prefix="/inventory/pops")
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.view"))]
MISSING_LIMIT = 1000  # how many POPs without coordinates the JSON names (the total is always given)


def _origin(site: Site) -> str:
    if pops.coords_are_inherited(site):
        return str(site.attrs[pops.COORDS_SOURCE_KEY]).removeprefix(pops.COORDS_SOURCE_PREFIX)
    return ""


@router.get("/map")
async def page(request: Request, info: Viewer) -> Response:
    tiles = get_state(request).settings.map_tile_url.strip()
    return render(
        request,
        "inventory/pop_map.html",
        info,
        tile_url=tiles if tile_origin(tiles) else "",
    )


@router.get("/map.json")
async def data(db: DB, _info: Viewer) -> JSONResponse:
    sites = (
        await db.execute(
            select(Site)
            .where(Site.attrs["internal"].astext.is_(None))  # the internal site is not a POP
            .order_by(Site.nemonico.nulls_last(), Site.name)
        )
    ).scalars()
    markers: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    total_missing = 0
    for s in sites:
        if s.lat is not None and s.lon is not None:
            markers.append(
                {
                    "id": s.id,
                    "nemo": s.nemonico,
                    "name": s.name,
                    "lat": s.lat,
                    "lon": s.lon,
                    "comuna": s.comuna,
                    "from": _origin(s) or None,  # None: the operator's own coordinates
                }
            )
        else:
            total_missing += 1
            if len(missing) < MISSING_LIMIT:
                missing.append({"id": s.id, "nemo": s.nemonico, "name": s.name})
    return JSONResponse({"markers": markers, "missing": missing, "missing_total": total_missing})
