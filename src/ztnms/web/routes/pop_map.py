"""POP map (Inventario > Mapa): POPs as points on Leaflet + OpenStreetMap, by their coordinates
(their own, or the fallback ones inherited from an external source). A POP without coordinates is
listed apart, never left out silently."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select

from ztnms.core import auth, pops, site_status
from ztnms.core.logging import get_logger
from ztnms.core.models import PopType, Site
from ztnms.web.app import render, tile_origin
from ztnms.web.deps import DB, get_state, require_permission

router = APIRouter(prefix="/inventory/pops")
log = get_logger("ztnms.pop_map")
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


async def _graph(request: Request, db: DB) -> tuple[list[dict[str, Any]], str | None]:
    """The external topology (one entry per active source) and, if it cannot be had, a notice.
    The map works without it: it then shows the POPs only."""
    try:
        from ztnms.modules.datasources import service, transport
    except ImportError:  # the datasources module is not installed
        return [], None
    if "datasources" not in get_state(request).modules.names:
        return [], None
    try:
        box = service.secret_box(get_state(request).settings.secret_key)
        return await transport.map_views(db, box), None
    except Exception as exc:  # never break the map because of an external source
        log.warning("map_graph_failed", error=type(exc).__name__)
        await db.rollback()
        return [], "No se pudo leer la topología del grafo externo."


@router.get("/map.json")
async def data(request: Request, db: DB, _info: Viewer) -> JSONResponse:
    sites = list(
        (
            await db.execute(
                select(Site)
                .where(Site.attrs["internal"].astext.is_(None))  # the internal site is not a POP
                .order_by(Site.nemonico.nulls_last(), Site.name)
            )
        ).scalars()
    )
    labels = {t.code: t.label for t in (await db.execute(select(PopType))).scalars()}
    states = await site_status.states(db, [s.id for s in sites])
    views, notice = await _graph(request, db)
    places: dict[str, dict[str, Any]] = {}  # external places by nemonic (first source wins)
    sources: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    seen_links: set[tuple[Any, ...]] = set()
    for v in views:
        ans = v["overview"]
        sources.append(
            {"source": v["source"].name, "state": ans.state, "age_s": ans.age_s, "error": ans.error}
        )
        if not ans.usable:
            continue
        for p in ans.data["places"]:
            places.setdefault(p["nemo"], {**p, "source": v["source"].name})
        for ln in ans.data["links"]:  # two sources of the same graph must not draw a link twice
            key = (ln["a"], ln["b"], ln["kind"], tuple(ln["techs"]))
            if key not in seen_links:
                seen_links.add(key)
                links.append({**ln, "source": v["source"].name})

    markers: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    total_missing = 0
    local_nemos: set[str] = set()
    coords: dict[str, tuple[float, float]] = {}
    for s in sites:
        place = places.get(s.nemonico or "")
        lat, lon, origin = s.lat, s.lon, _origin(s) or None
        if (lat is None or lon is None) and place and place["lat"] is not None:
            lat, lon, origin = (
                place["lat"],
                place["lon"],
                place["source"],
            )  # fallback, not synced yet
        if s.nemonico:
            local_nemos.add(s.nemonico)
        if lat is not None and lon is not None:
            if s.nemonico:
                coords[s.nemonico] = (lat, lon)
            markers.append(
                {
                    "id": s.id,
                    "nemo": s.nemonico,
                    "name": s.name,
                    "lat": lat,
                    "lon": lon,
                    "comuna": s.comuna,
                    "tipo": s.tipo,
                    "tipo_label": labels.get(s.tipo or ""),
                    "from": origin,  # None: the operator's own coordinates
                    "local": True,
                    "status": states[s.id].as_dict(),
                    "status_color": states[s.id].color,
                    "hosts": place["hosts"] if place else [],
                }
            )
        else:
            total_missing += 1
            if len(missing) < MISSING_LIMIT:
                missing.append({"id": s.id, "nemo": s.nemonico, "name": s.name})
    # places that exist only in the external graph: they carry the transport chain too
    for nemo, place in places.items():
        if nemo in local_nemos or place["lat"] is None:
            continue
        coords[nemo] = (place["lat"], place["lon"])
        markers.append(
            {
                "id": None,
                "nemo": nemo,
                "name": place["name"],
                "lat": place["lat"],
                "lon": place["lon"],
                "comuna": place["comuna"],
                "from": place["source"],
                "local": False,
                "hosts": place["hosts"],
            }
        )
    drawable = [ln for ln in links if ln["a"] in coords and ln["b"] in coords]
    return JSONResponse(
        {
            "markers": markers,
            "links": drawable,
            "links_undrawn": len(links) - len(drawable),  # an end without coordinates
            "missing": missing,
            "missing_total": total_missing,
            "types": [{"code": c, "label": lb} for c, lb in sorted(labels.items())],
            "graph": {"sources": sources, "notice": notice},
        }
    )
