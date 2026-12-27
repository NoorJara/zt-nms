"""JSON API of POPs (ADR-037): ``/api/v1/pops`` and its alias ``/api/v1/sites``.

A POP is a site identified by its unique mnemonic. Reading needs the inventory view permission;
creating, editing and deleting need the inventory edit permission (operator).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ztnms.core import auth, pops
from ztnms.core import inventory as inv
from ztnms.core.models import Node, Site
from ztnms.core.roles import UserRole
from ztnms.web.audit import audit_action, snap_site
from ztnms.web.deps import CSRF, DB, require_permission, require_role

Viewer = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.view"))]
Editor = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.edit"))]
# deleting a POP is reserved to the administrator, in the API as in the screen (ADR-047, addendum)
AdminOnly = Annotated[auth.SessionInfo, Depends(require_role(UserRole.ADMIN))]


class PopIn(BaseModel):
    nemonico: str | None = Field(default=None, max_length=40)
    name: str | None = Field(default=None, max_length=120)
    tipo: str | None = Field(default=None, max_length=50)
    region: str | None = Field(default=None, max_length=120)
    direccion: str | None = Field(default=None, max_length=300)
    comuna: str | None = Field(default=None, max_length=100)
    lat: float | None = None
    lon: float | None = None


class TypeIn(BaseModel):
    code: str = Field(max_length=50)
    label: str = Field(default="", max_length=80)


def build_router(prefix: str) -> APIRouter:
    router = APIRouter(prefix=prefix)

    async def _get(db: DB, nemonico: str) -> Site:
        site = await pops.by_nemonico(db, nemonico)
        if site is None:
            raise HTTPException(404, "POP no encontrado.")
        return site

    async def _nodes(db: DB, site: Site) -> int:
        stmt = select(func.count()).where(Node.site_id == site.id)
        return int((await db.execute(stmt)).scalar_one())

    @router.get("")
    async def list_pops(
        db: DB,
        _info: Viewer,
        q: str = "",
        tipo: str = "",
        region: str = "",
        page: int = 1,
        per_page: int = 50,
    ) -> dict[str, Any]:
        found = await pops.list_pops(
            db, q=q, tipo=tipo, region=region, page=page, per_page=per_page
        )
        return {
            "total": found.total,
            "page": found.page,
            "per_page": found.per_page,
            "items": [pops.pop_dict(s, n) for s, n in found.rows],
        }

    @router.get("/types")
    async def list_types(db: DB, _info: Viewer) -> list[dict[str, Any]]:
        return [{"code": t.code, "label": t.label} for t in await pops.type_codes(db)]

    @router.post("/types", status_code=201, dependencies=[CSRF])
    async def add_type(request: Request, db: DB, info: Editor, body: TypeIn) -> dict[str, Any]:
        try:
            row = await pops.add_type(db, body.code, body.label)
        except pops.PopError as exc:
            raise HTTPException(422, str(exc)) from None
        await audit_action(
            request, db, "pop_type.create", object_type="pop_type", summary=f"Tipo {row.code}"
        )
        await db.commit()
        return {"code": row.code, "label": row.label}

    @router.delete("/types/{code}", status_code=204, dependencies=[CSRF])
    async def delete_type(request: Request, db: DB, info: Editor, code: str) -> None:
        try:
            await pops.delete_type(db, code.upper())
        except pops.PopError as exc:
            raise HTTPException(409, str(exc)) from None
        await audit_action(
            request, db, "pop_type.delete", object_type="pop_type", summary=f"Tipo {code}"
        )
        await db.commit()

    @router.post("", status_code=201, dependencies=[CSRF])
    async def create_pop(request: Request, db: DB, info: Editor, body: PopIn) -> dict[str, Any]:
        try:
            async with db.begin_nested():
                code = pops.validate_nemonico(body.nemonico)
                if code is None:
                    raise pops.PopError("El nemónico es obligatorio.")
                site = await inv.save_site(
                    db, site=None, name=(body.name or "").strip() or code, region=body.region or ""
                )
                await pops.apply_fields(
                    db,
                    site,
                    nemonico=code,
                    tipo=body.tipo,
                    direccion=body.direccion,
                    comuna=body.comuna,
                    lat=body.lat,
                    lon=body.lon,
                )
        except (pops.PopError, inv.InventoryError) as exc:
            raise HTTPException(422, str(exc)) from None
        await audit_action(
            request,
            db,
            "site.create",
            object_type="site",
            object_id=site.id,
            summary=f"POP {code} creado",
            after=snap_site(site),
        )
        await db.commit()
        return pops.pop_dict(site, 0)

    @router.get("/{nemonico}")
    async def get_pop(db: DB, _info: Viewer, nemonico: str) -> dict[str, Any]:
        site = await _get(db, nemonico)
        return pops.pop_dict(site, await _nodes(db, site))

    @router.put("/{nemonico}", dependencies=[CSRF])
    async def update_pop(
        request: Request, db: DB, info: Editor, nemonico: str, body: PopIn
    ) -> dict[str, Any]:
        site = await _get(db, nemonico)
        before = snap_site(site)
        sent = body.model_fields_set
        try:
            async with db.begin_nested():
                if "name" in sent or "region" in sent:
                    site = await inv.save_site(
                        db,
                        site=site,
                        name=(body.name or site.name) if "name" in sent else site.name,
                        region=(body.region or "") if "region" in sent else site.region or "",
                        snmp_credential_id=site.snmp_credential_id,
                        cli_method=inv.CliMethod(site.cli_method) if site.cli_method else None,
                        cli_port=site.cli_port,
                    )
                fields = {
                    k: getattr(body, k)
                    for k in ("nemonico", "tipo", "direccion", "comuna", "lat", "lon")
                    if k in sent
                }
                await pops.apply_fields(db, site, **fields)
        except (pops.PopError, inv.InventoryError) as exc:
            raise HTTPException(422, str(exc)) from None
        await audit_action(
            request,
            db,
            "site.update",
            object_type="site",
            object_id=site.id,
            summary=f"POP {site.nemonico or site.name} actualizado",
            before=before,
            after=snap_site(site),
        )
        await db.commit()
        return pops.pop_dict(site, await _nodes(db, site))

    @router.delete("/{nemonico}", status_code=204, dependencies=[CSRF])
    async def delete_pop(request: Request, db: DB, info: AdminOnly, nemonico: str) -> None:
        site = await _get(db, nemonico)
        snap = snap_site(site)
        try:
            await pops.delete_pop(db, site)
        except pops.PopError as exc:
            raise HTTPException(409, str(exc)) from None
        await audit_action(
            request,
            db,
            "site.delete",
            object_type="site",
            object_id=site.id,
            summary=f"POP {nemonico} borrado",
            before=snap,
        )
        await db.commit()

    return router


pops_router = build_router("/api/v1/pops")
sites_alias_router = build_router("/api/v1/sites")
