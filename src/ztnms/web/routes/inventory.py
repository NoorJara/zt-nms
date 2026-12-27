"""Inventory pages: SNMP credential profiles (admin), sites and nodes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from ztnms.core import (
    audit,
    auth,
    bulk_lock,
    coverage,
    deletion,
    export,
    node_interfaces,
    node_sites,
    node_status,
    pipeline,
    pops,
    site_status,
    ssh_hostkeys,
)
from ztnms.core import cli_credentials as pool
from ztnms.core import inventory as inv
from ztnms.core import policy as pol
from ztnms.core.catalog import catalog_counts
from ztnms.core.config import Settings
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.logging import get_logger
from ztnms.core.models import (
    CatalogItem,
    CliCredential,
    MonitoredItem,
    Node,
    NodeComponent,
    NodeStage,
    Site,
    SnmpCredential,
)
from ztnms.core.roles import UserRole
from ztnms.modules.poller.runner import next_snmp_release
from ztnms.web.app import render
from ztnms.web.audit import audit_action, snap_credential, snap_node, snap_site
from ztnms.web.deps import CSRF, DB, get_state, require_permission, require_role

router = APIRouter(prefix="/inventory")
log = get_logger("ztnms.inventory")

Viewer = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.view"))]
Editor = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.edit"))]
AdminOnly = Annotated[auth.SessionInfo, Depends(require_role(UserRole.ADMIN))]
CredAdmin = Annotated[auth.SessionInfo, Depends(require_permission("core.credentials.manage"))]


def _box(request: Request) -> SecretBox:
    try:
        return SecretBox(get_state(request).settings.secret_key)
    except CryptoError as exc:
        raise HTTPException(500, f"Credenciales no disponibles: {exc}") from None


def _opt_int(value: Any) -> int | None:
    return int(value) if value not in (None, "") else None


def _opt_float(value: Any) -> float | None:
    return float(str(value).replace(",", ".")) if value not in (None, "") else None


def _opt_enum(cls: Any, value: Any) -> Any:
    return cls(value) if value not in (None, "") else None


async def _form(request: Request) -> dict[str, str]:
    return {k: v for k, v in (await request.form()).items() if isinstance(v, str)}


def _can(request: Request, info: auth.SessionInfo, perm: str) -> bool:
    return UserRole(info.user.role).at_least(get_state(request).permissions[perm])


def _module_active(request: Request, name: str) -> bool:
    return get_state(request).modules.get(name) is not None


async def credential_choices(db: DB) -> list[SnmpCredential]:
    return list((await db.execute(select(SnmpCredential).order_by(SnmpCredential.name))).scalars())


# --- credential profiles (admin) ----------------------------------------------------------------


async def _credentials_page(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: Any
) -> Response:
    creds = await credential_choices(db)
    usage = {c.id: await inv.credential_usage(db, c.id) for c in creds}
    return render(
        request,
        "inventory/credentials.html",
        info,
        credentials=creds,
        usage=usage,
        default_id=await inv.get_default_credential_id(db),
        snmp_active=_module_active(request, "snmp"),
        enums=_enums(),
        status_code=status_code,
        **ctx,
    )


def _enums() -> dict[str, list[Any]]:
    return {
        "versions": list(inv.SnmpVersion),
        "levels": list(inv.SecurityLevel),
        "auth": list(inv.AuthProtocol),
        "priv": list(inv.PrivProtocol),
        "roles": list(inv.NodeRole),
        "cli": list(inv.CliMethod),
    }


def _credential_fields(form: dict[str, str]) -> dict[str, Any]:
    return {
        "name": form.get("name", ""),
        "version": inv.SnmpVersion(form.get("version") or "v2c"),
        "community": form.get("community") or None,
        "username": form.get("username") or None,
        "security_level": _opt_enum(inv.SecurityLevel, form.get("security_level")),
        "auth_protocol": _opt_enum(inv.AuthProtocol, form.get("auth_protocol")),
        "auth_key": form.get("auth_key") or None,
        "priv_protocol": _opt_enum(inv.PrivProtocol, form.get("priv_protocol")),
        "priv_key": form.get("priv_key") or None,
        "context_name": form.get("context_name", ""),
        # checkbox: absent means unmarked, so the form must always show the stored value
        "use_for_traps": form.get("use_for_traps") == "1",
    }


@router.get("/credentials")
async def credentials(request: Request, db: DB, info: CredAdmin) -> Response:
    return await _credentials_page(request, db, info)


@router.get("/credentials/new")
async def credential_new(request: Request, info: CredAdmin) -> Response:
    return render(request, "inventory/_credential_form.html", info, dialog=True, enums=_enums())


@router.get("/credentials/{cred_id}")
async def credential_edit(request: Request, db: DB, info: CredAdmin, cred_id: int) -> Response:
    cred = await db.get(SnmpCredential, cred_id)
    if cred is None:
        raise HTTPException(404, "Perfil no encontrado.")
    return await _credentials_page(request, db, info, editing=cred)


@router.post("/credentials", dependencies=[CSRF])
async def credential_save(request: Request, db: DB, info: CredAdmin) -> Response:
    form = await _form(request)
    dialog = request.query_params.get("dialog") == "1"
    cred_id = _opt_int(form.get("id"))
    if dialog and cred_id is not None:
        raise HTTPException(400, "El diálogo solo permite crear credenciales.")
    existing = await db.get(SnmpCredential, cred_id) if cred_id else None
    if cred_id and existing is None:
        raise HTTPException(404, "Perfil no encontrado.")
    before = snap_credential(existing) if existing else None
    old_secret = existing.secret_enc if existing else None
    old_default = await inv.get_default_credential_id(db)
    try:
        async with db.begin_nested():
            cred = await inv.save_credential(
                db, _box(request), credential=existing, **_credential_fields(form)
            )
            if form.get("make_default"):
                await inv.set_default_credential(db, cred.id, user_id=info.user.id)
    except (inv.InventoryError, ValueError) as exc:
        if dialog:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return await _credentials_page(
            request, db, info, error=str(exc), editing=existing, status_code=400
        )
    after = snap_credential(cred)
    if before is not None:
        before, after = audit.changes(before, after)
    after["credencial_cambiada"] = old_secret is None or cred.secret_enc != old_secret
    new_default = await inv.get_default_credential_id(db)
    if new_default != old_default:
        after["por_defecto"] = True
    await audit_action(
        request,
        db,
        "credential.create" if existing is None else "credential.update",
        object_type="snmp_credential",
        object_id=cred.id,
        summary=f"Perfil SNMP {cred.name} ({cred.version}) guardado",
        before=before,
        after=after,
    )
    await db.commit()
    log.info("credential_saved", by=info.user.id, credential_id=cred.id, version=cred.version)
    if dialog:
        return JSONResponse(
            {"id": cred.id, "label": f"{cred.name} ({cred.version})"}, status_code=201
        )
    return RedirectResponse("/inventory/credentials?saved=1", status_code=303)


@router.post("/credentials/default", dependencies=[CSRF])
async def credential_default(request: Request, db: DB, info: CredAdmin) -> Response:
    form = await _form(request)
    old_default = await inv.get_default_credential_id(db)
    new_id = _opt_int(form.get("credential_id"))
    try:
        await inv.set_default_credential(db, new_id, user_id=info.user.id)
    except inv.InventoryError as exc:
        return await _credentials_page(request, db, info, error=str(exc), status_code=400)
    await audit_action(
        request,
        db,
        "credential.default",
        object_type="snmp_credential",
        object_id=new_id,
        summary="Perfil SNMP por defecto cambiado",
        before={"credential_id": old_default},
        after={"credential_id": new_id},
    )
    await db.commit()
    log.info("default_credential_set", by=info.user.id, credential_id=form.get("credential_id"))
    return RedirectResponse("/inventory/credentials?saved=1", status_code=303)


@router.post("/credentials/{cred_id}/delete", dependencies=[CSRF])
async def credential_delete(request: Request, db: DB, info: CredAdmin, cred_id: int) -> Response:
    cred = await db.get(SnmpCredential, cred_id)
    if cred is None:
        raise HTTPException(404, "Perfil no encontrado.")
    before = snap_credential(cred)
    try:
        async with db.begin_nested():
            await inv.delete_credential(db, cred)
    except inv.InventoryError as exc:
        return await _credentials_page(request, db, info, error=str(exc), status_code=400)
    await audit_action(
        request,
        db,
        "credential.delete",
        object_type="snmp_credential",
        object_id=cred_id,
        summary=f"Perfil SNMP {before['name']} eliminado",
        before=before,
    )
    await db.commit()
    log.info("credential_deleted", by=info.user.id, credential_id=cred_id)
    return RedirectResponse("/inventory/credentials", status_code=303)


# --- sites --------------------------------------------------------------------------------------


async def _sites_page(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: Any
) -> Response:
    qp = request.query_params
    page = await pops.list_pops(
        db,
        q=qp.get("q", ""),
        tipo=qp.get("tipo", ""),
        empty=qp.get("empty") == "1",
        page=int(qp["page"]) if qp.get("page", "").isdigit() else 1,
        per_page=50,
    )
    sites = [s for s, _ in page.rows]
    counts = {s.id: n for s, n in page.rows}
    editing = ctx.get("editing")
    if editing is not None and editing not in sites:
        sites.append(editing)  # the one being edited is always listed, wherever the page is
    creds = await credential_choices(db)
    return render(
        request,
        "inventory/sites.html",
        info,
        sites=sites,
        counts=counts,
        site_states=await site_status.states(db, [s.id for s in sites]),
        empty_filter=qp.get("empty") == "1",
        empty_total=(
            await pops.list_pops(
                db, q=qp.get("q", ""), tipo=qp.get("tipo", ""), empty=True, per_page=1
            )
        ).total,
        pop_page=page,
        pop_types=await pops.type_codes(db),
        credentials=creds,
        cli_credentials=list(
            (await db.execute(select(CliCredential).order_by(CliCredential.name))).scalars()
        ),
        site_chains={s.id: await pool.chain(db, "site", s.id) for s in sites},
        cred_names={c.id: f"{c.name} ({c.version})" for c in creds},
        default_id=await inv.get_default_credential_id(db),
        can_edit=_can(request, info, "core.inventory.edit"),
        is_admin=UserRole(info.user.role).at_least(UserRole.ADMIN),
        enums=_enums(),
        full=qp.get("cols") == "all",  # region, comuna, dirección and the SNMP/CLI inheritance
        status_code=status_code,
        **ctx,
    )


@router.get("/pops")
async def sites(request: Request, db: DB, info: Viewer) -> Response:
    return await _sites_page(request, db, info)


@router.get("/pops/{site_id}/nodes")
async def pop_nodes(request: Request, db: DB, info: Viewer, site_id: int) -> Response:
    """The nodes of a POP, for the row of the POP list that is expanded (HTMX fragment)."""
    rows = list(
        (
            await db.execute(
                select(Node)
                .where(Node.site_id == site_id, Node.origin != "internal")
                .order_by(Node.mgmt_ip)
                .limit(200)
            )
        ).scalars()
    )
    return render(request, "inventory/_pop_nodes.html", info, nodes=rows)


@router.get("/pops/{site_id}")
async def site_edit(request: Request, db: DB, info: Editor, site_id: int) -> Response:
    site = await db.get(Site, site_id)
    if site is None:
        raise HTTPException(404, "Sitio no encontrado.")
    return await _sites_page(request, db, info, editing=site)


@router.post("/pops", dependencies=[CSRF])
async def site_save(request: Request, db: DB, info: Editor) -> Response:
    form = await _form(request)
    site_id = _opt_int(form.get("id"))
    existing = await db.get(Site, site_id) if site_id else None
    if site_id and existing is None:
        raise HTTPException(404, "Sitio no encontrado.")
    before = snap_site(existing) if existing else None
    try:
        async with db.begin_nested():
            code = pops.validate_nemonico(form.get("nemonico", ""))
            name = form.get("name", "").strip() or code or ""
            site = await inv.save_site(
                db,
                site=existing,
                name=name,
                region=form.get("region", ""),
                snmp_credential_id=_opt_int(form.get("snmp_credential_id")),
                cli_method=_opt_enum(inv.CliMethod, form.get("cli_method")),
                cli_port=_opt_int(form.get("cli_port")),
            )
            await pops.apply_fields(
                db,
                site,
                nemonico=code,
                tipo=form.get("tipo", ""),
                direccion=form.get("direccion", ""),
                comuna=form.get("comuna", ""),
                lat=_opt_float(form.get("lat")),
                lon=_opt_float(form.get("lon")),
                require_nemonico=existing is None,  # a new POP always has a mnemonic
            )
            await pool.set_chain(
                db,
                "site",
                site.id,
                [_opt_int(form.get(f"cred_{i}")) for i in (1, 2, 3)],
            )
    except (inv.InventoryError, pool.CliCredentialsError, pops.PopError, ValueError) as exc:
        return await _sites_page(
            request, db, info, error=str(exc), editing=existing, status_code=400
        )
    after = snap_site(site)
    if before is not None:
        before, after = audit.changes(before, after)
    await audit_action(
        request,
        db,
        "site.create" if existing is None else "site.update",
        object_type="site",
        object_id=site.id,
        summary=f"POP {site.nemonico or site.name} guardado",
        before=before,
        after=after,
    )
    await db.commit()
    log.info(
        "site_saved", by=info.user.id, site_id=site.id, snmp_credential_id=site.snmp_credential_id
    )
    return RedirectResponse("/inventory/pops?saved=1", status_code=303)


# --- nodes --------------------------------------------------------------------------------------


@router.get("/nodes")
async def nodes(
    request: Request,
    db: DB,
    info: Viewer,
    site: str = "",
    vendor: str = "",
    role: str = "",
    tipo: str = "",
    status: str = "",
    nopop: str = "",
    pop: str = "",
    q: str = "",
    page: int = 1,
    per_page: int = 50,
) -> Response:
    per_page = max(10, min(per_page, 500))
    page = max(1, page)
    code = pops.normalize_nemonico(pop)
    site_id = _opt_int(site) if site.isdigit() else None
    if code:  # a mnemonic names one POP: resolve it so the list and the exports share the filter
        found = await pops.by_nemonico(db, code)
        site_id = found.id if found else -1  # unknown mnemonic -> empty list
        site = str(site_id) if found else ""
    flt = export.Filter(site_id=site_id, vendor=vendor, role=role)
    stmt = flt.apply(
        select(Node, Site.name, Site.nemonico, Site.attrs, Site.tipo)
        .outerjoin(Site, Site.id == Node.site_id)
        .where(Node.origin != "internal")  # the system's own node is not a network node
        .order_by(Site.nemonico.nulls_last(), Site.name, Node.mgmt_ip)
    )
    if nopop == "1":
        stmt = stmt.where(pops.without_pop_clause())
    tipo = tipo.strip().upper()
    if tipo:
        stmt = stmt.where(Node.tipo == tipo)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                func.text(Node.mgmt_ip).like(like),
                func.text(Node.safe_ip).like(like),
                Node.sys_name.ilike(like),
                Node.display_name.ilike(like),
                Node.model.ilike(like),
                Node.vendor.ilike(like),
                Site.nemonico.ilike(like),
                Site.name.ilike(like),
            )
        )
    if status in ("up", "down", "warning", "unmonitored"):
        stmt = stmt.where(Node.mon_status == status)
    else:
        status = ""
    vendors = sorted(
        v
        for (v,) in await db.execute(
            select(Node.vendor).where(Node.origin != "internal").distinct()
        )
        if v
    )
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (await db.execute(stmt.limit(per_page).offset((page - 1) * per_page))).all()
    pop_options = list(
        (
            await db.execute(
                select(Site).where(Site.nemonico.is_not(None)).order_by(Site.nemonico).limit(5000)
            )
        ).scalars()
    )
    stages = get_state(request).modules.pipeline_stages
    ids = [r[0].id for r in rows]
    by_node: dict[int, dict[str, Any]] = {}
    if ids:
        for st in (await db.execute(select(NodeStage).where(NodeStage.node_id.in_(ids)))).scalars():
            by_node.setdefault(st.node_id, {})[st.stage] = st
    items = (
        dict(
            (
                await db.execute(
                    select(CatalogItem.node_id, func.count())
                    .where(CatalogItem.node_id.in_(ids), CatalogItem.gone_at.is_(None))
                    .group_by(CatalogItem.node_id)
                )
            ).all()
        )
        if ids
        else {}
    )
    return render(
        request,
        "inventory/nodes.html",
        info,
        pipeline_state={i: pipeline.summary(stages, by_node.get(i, {})) for i in ids},
        catalog_items=items,
        coverage_of=await coverage.of_nodes(
            db, ids, expected=get_state(request).settings.poller_shards_total
        ),
        hk_of=await ssh_hostkeys.states(db, ids),
        empty_sites=(await pops.list_pops(db, empty=True, per_page=1)).total,
        rows=rows,
        site_types={t.code: t.label for t in await pops.type_codes(db)},
        sites=pop_options,
        pop_filter=code or "",
        q=q.strip(),
        page=page,
        per_page=per_page,
        total=total,
        pages=max(1, (total + per_page - 1) // per_page),
        site_filter=flt.site_id,
        nopop=nopop == "1",
        vendor_filter=vendor,
        role_filter=role,
        tipo_filter=tipo,
        node_types=await inv.node_type_codes(db),
        status_filter=status,
        vendors=vendors,
        roles=list(inv.NodeRole),
        list_query=urlencode(
            {
                k: v
                for k, v in (
                    ("site", site),
                    ("pop", code or ""),
                    ("nopop", nopop),
                    ("q", q.strip()),
                    ("vendor", vendor),
                    ("role", role),
                    ("status", status),
                    ("per_page", str(per_page) if per_page != 50 else ""),
                )
                if v
            }
        ),
        export_query=urlencode(
            {k: v for k, v in (("site", site), ("vendor", vendor), ("role", role)) if v}
        ),
        can_add=_module_active(request, "discovery") and _can(request, info, "core.inventory.edit"),
        can_apply=_can(request, info, "core.monpolicy.manage"),
        can_delete=UserRole(info.user.role).at_least(UserRole.ADMIN),
        can_override=_can(request, info, "core.policies.manage"),
        discover_items=[(n, pol.FIELD_LABELS[n][1]) for n in pol.DISCOVER_FIELDS],
        override_applied=request.query_params.get("override_applied", ""),
    )


def _export_filter(site: str, vendor: str, role: str) -> export.Filter:
    return export.Filter(site_id=int(site) if site.isdigit() else None, vendor=vendor, role=role)


@router.get("/export.csv")
async def export_csv(
    db: DB,
    _info: Viewer,
    what: str = "nodes",
    site: str = "",
    vendor: str = "",
    role: str = "",
) -> Response:
    """One table (nodes, sites, components or interfaces) as CSV, with the list filters."""
    if what not in export.BUILDERS:
        raise HTTPException(400, f"Tabla desconocida; use una de: {', '.join(export.SHEETS)}.")
    table = await export.BUILDERS[what](db, _export_filter(site, vendor, role))
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    return Response(
        export.to_csv(table),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="inventario-{what}-{stamp}.csv"'},
    )


@router.get("/export.xlsx")
async def export_xlsx(
    db: DB, _info: Viewer, site: str = "", vendor: str = "", role: str = ""
) -> Response:
    """The whole inventory as one Excel workbook (one sheet per table), with the list filters."""
    flt = _export_filter(site, vendor, role)
    tables = [(name, await export.BUILDERS[name](db, flt)) for name in export.SHEETS]
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    return Response(
        export.to_xlsx(tables),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="inventario-{stamp}.xlsx"'},
    )


async def _interfaces_ctx(db: DB, node_id: int, flt: str) -> dict[str, Any]:
    summ = await node_interfaces.summary(db, node_id)
    current = node_interfaces.normalize_filter(flt)
    return {
        "node_id": node_id,
        "if_filter": current,
        "if_counts": summ.counts(),
        "if_rows": node_interfaces.apply_filter(summ.rows, current),
    }


async def _name_fragment(
    request: Request, db: DB, info: auth.SessionInfo, node: Node, **ctx: Any
) -> Response:
    return render(
        request,
        "inventory/_node_name.html",
        info,
        node=node,
        can_edit=_can(request, info, "core.inventory.edit"),
        **ctx,
    )


@router.get("/nodes/{node_id}/name")
async def node_name_show(request: Request, db: DB, info: Viewer, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    return await _name_fragment(request, db, info, node)


@router.get("/nodes/{node_id}/name/edit")
async def node_name_edit(request: Request, db: DB, info: Editor, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    return await _name_fragment(request, db, info, node, editing_name=True)


@router.post("/nodes/{node_id}/name", dependencies=[CSRF])
async def node_name_save(request: Request, db: DB, info: Editor, node_id: int) -> Response:
    """Set (or clear) the name the operator gives the node; cleared = the discovered sysName."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    name = (await _form(request)).get("display_name", "").strip()
    if len(name) > 255:
        return await _name_fragment(
            request, db, info, node, editing_name=True, name_error="Máximo 255 caracteres."
        )
    before = {"display_name": node.display_name}
    node.display_name = name or None
    await audit_action(
        request,
        db,
        "node.rename",
        object_type="node",
        object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: nombre "
        + ("cambiado" if name else "quitado (vuelve al sysName)"),
        before=before,
        after={"display_name": node.display_name},
    )
    await db.commit()
    if request.headers.get("HX-Request") == "true":
        return await _name_fragment(request, db, info, node)
    return RedirectResponse(f"/inventory/nodes/{node_id}", status_code=303)


async def _edit_ctx(db: DB, node: Node) -> dict[str, Any]:
    pops_q = select(Site).where(Site.nemonico.is_not(None)).order_by(Site.nemonico).limit(5000)
    return {
        "node_site": await db.get(Site, node.site_id),
        "credentials": await credential_choices(db),
        "roles": list(inv.NodeRole),
        "node_types": await inv.node_type_codes(db),
        "cli_methods": list(inv.CliMethod),
        "pop_options": list((await db.execute(pops_q)).scalars()),
    }


async def _edit_form(
    request: Request, db: DB, info: auth.SessionInfo, node: Node, **ctx: Any
) -> Response:
    return render(
        request, "inventory/_node_edit.html", info, node=node, **await _edit_ctx(db, node), **ctx
    )


@router.get("/nodes/{node_id}/edit")
async def node_edit_form(request: Request, db: DB, info: Editor, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    return await _edit_form(request, db, info, node)


@router.post("/nodes/{node_id}/edit", dependencies=[CSRF])
async def node_edit_save(request: Request, db: DB, info: Editor, node_id: int) -> Response:
    """Change IP, POP, role, SNMP credential and CLI access of a node. A new IP or a new SNMP
    credential queues the node for re-identification (the old fingerprint may not be valid)."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = await _form(request)
    htmx = request.headers.get("HX-Request") == "true"
    before = snap_node(node)
    old_ip, old_cred = str(node.mgmt_ip), node.snmp_credential_id
    try:
        async with db.begin_nested():
            ip = inv.normalize_ip(form.get("mgmt_ip", "") or old_ip)
            if ip != old_ip:
                taken = (
                    await db.execute(select(Node.id).where(Node.mgmt_ip == ip, Node.id != node.id))
                ).scalar_one_or_none()
                if taken is not None:
                    raise inv.InventoryError(f"Ya existe otro nodo con la IP {ip}.")
                node.mgmt_ip = ip
            code = pops.validate_nemonico(form.get("pop", ""))
            if code is not None:
                target = await pops.by_nemonico(db, code)
                if target is None:
                    raise inv.InventoryError(
                        f"El sitio {code} no existe. "
                        "Puede crearlo al incorporar un nodo en «Inventario → Nodos»."
                    )
                node.site_id = target.id
            node.role = inv.NodeRole(form.get("role") or node.role).value
            raw_safe = form.get("safe_ip", "").strip()
            node.safe_ip = inv.normalize_ip(raw_safe) if raw_safe else None
            new_tipo = await inv.normalize_tipo(db, form.get("tipo_nodo"))
            if new_tipo != node.tipo:  # the operator changed it: the auto suggestion never returns
                node.attrs = {**(node.attrs or {}), "tipo_source": "manual"}
            node.tipo = new_tipo
            alt_id = _opt_int(form.get("snmp_credential_alt_id"))
            if alt_id is not None and await db.get(SnmpCredential, alt_id) is None:
                raise inv.InventoryError("El perfil SNMP de respaldo no existe.")
            node.snmp_credential_alt_id = alt_id
            cred_id = _opt_int(form.get("snmp_credential_id"))
            if cred_id is not None and await db.get(SnmpCredential, cred_id) is None:
                raise inv.InventoryError("El perfil SNMP elegido no existe.")
            if alt_id is not None and alt_id == cred_id:
                raise inv.InventoryError("El perfil de respaldo debe ser distinto del principal.")
            node.snmp_credential_id = cred_id
            method = _opt_enum(inv.CliMethod, form.get("cli_method"))
            port = _opt_int(form.get("cli_port"))
            if port is not None and not 1 <= port <= 65535:
                raise inv.InventoryError("Puerto CLI inválido.")
            node.cli_method = method.value if method else None
            node.cli_port = port
            await db.flush()
    except (inv.InventoryError, pops.PopError, ValueError) as exc:
        await db.rollback()
        node = await db.get(Node, node_id) or node
        message = str(exc)
        if htmx:
            return await _edit_form(request, db, info, node, error=message, form=form)
        return await _edit_form(request, db, info, node, error=message, form=form, status_code=400)
    queued: list[str] = []
    changed_probe = str(node.mgmt_ip) != old_ip or node.snmp_credential_id != old_cred
    if changed_probe:
        stages = get_state(request).modules.pipeline_stages
        if stages:
            queued = await pipeline.enqueue(db, node.id, stages, only=["identify"])
    after = snap_node(node)
    before, after = audit.changes(before, after)
    await audit_action(
        request,
        db,
        "node.update",
        object_type="node",
        object_id=node.id,
        summary=f"Nodo {old_ip} editado"
        + (f" (re-incorporación en cola: {', '.join(queued)})" if queued else ""),
        before=before,
        after={**after, "rediscovery_queued": bool(queued)},
    )
    await db.commit()
    log.info("node_edited", by=info.user.id, node_id=node.id, rediscovery=bool(queued))
    target_url = f"/inventory/nodes/{node.id}?saved=1" + ("&queued=1" if queued else "")
    if htmx:
        return Response(status_code=204, headers={"HX-Redirect": target_url})
    return RedirectResponse(target_url, status_code=303)


@router.post("/nodes/{node_id}/site", dependencies=[CSRF])
async def node_site_save(request: Request, db: DB, info: Editor, node_id: int) -> Response:
    """Complete or correct the data of the node's POP from the node screen: type, coordinates and
    name. Only those fields change (the rest of the POP is untouched)."""
    node = await db.get(Node, node_id)
    site = await db.get(Site, node.site_id) if node else None
    if node is None or site is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = await _form(request)
    before = snap_site(site)
    await bulk_lock.serialize(db)  # the access of a site reaches all its nodes
    try:
        async with db.begin_nested():
            if form.get("pop_name", "").strip():
                site.name = form["pop_name"].strip()[:120]
            await pops.apply_fields(
                db,
                site,
                tipo=form.get("tipo", ""),
                lat=_opt_float(form.get("lat")),
                lon=_opt_float(form.get("lon")),
            )
            if form.get("access") == "1":  # the access of the site, inherited by its nodes
                cred = _opt_int(form.get("snmp_credential_id"))
                if cred is not None and await db.get(SnmpCredential, cred) is None:
                    raise ValueError("El perfil SNMP elegido no existe.")
                site.snmp_credential_id = cred
                method = _opt_enum(inv.CliMethod, form.get("cli_method"))
                site.cli_method = method.value if method else None
                site.cli_port = _opt_int(form.get("cli_port"))
                await pool.set_chain(
                    db, "site", site.id, [_opt_int(form.get(f"cred_{i}")) for i in (1, 2, 3)]
                )
    except (pops.PopError, pool.CliCredentialsError, ValueError, IntegrityError) as exc:
        await db.rollback()
        return RedirectResponse(
            f"/inventory/nodes/{node_id}?site_error={quote(str(exc)[:200])}", status_code=303
        )
    before, after = audit.changes(before, snap_site(site))
    await audit_action(
        request,
        db,
        "site.update",
        object_type="site",
        object_id=site.id,
        summary=f"POP {site.nemonico or site.name} editado desde el nodo {node.mgmt_ip}",
        before=before,
        after=after,
    )
    await db.commit()
    return RedirectResponse(f"/inventory/nodes/{node_id}?site_saved=1", status_code=303)


@router.get("/nodes/{node_id}/status")
async def node_status_fragment(request: Request, db: DB, info: Viewer, node_id: int) -> Response:
    """HTMX fragment: the node's current CPU / RAM / uptime / temperature (polled values)."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    settings = get_state(request).settings
    policy = await pol.effective_policy(db, node, settings)
    tiles = await node_status.status_tiles(db, node_id)
    cov = (
        await coverage.of_nodes(
            db, [node_id], expected=get_state(request).settings.poller_shards_total
        )
    ).get(node_id)
    return render(
        request,
        "inventory/_node_status.html",
        info,
        node=node,
        node_id=node_id,
        tiles=tiles,
        cov=cov,
        next_snmp=await next_snmp_release(db, node, settings, policy, now=datetime.now(UTC)),
        availability_interval=settings.status_check_s,
    )


@router.get("/nodes/{node_id}/interfaces")
async def node_interfaces_fragment(
    request: Request, db: DB, info: Viewer, node_id: int, filter: str = ""
) -> Response:
    """HTMX fragment: the interface table (filtered) plus the counters, which keep their numbers
    and only move the highlight (out-of-band swap)."""
    if await db.get(Node, node_id) is None:
        raise HTTPException(404, "Nodo no encontrado.")
    ctx = await _interfaces_ctx(db, node_id, filter)
    return render(request, "inventory/_interfaces_fragment.html", info, **ctx)


def _rediscovery_text(policy: pol.EffectivePolicy, settings: Settings) -> str:
    valued = policy.values["rediscovery_hours"]
    seconds = (
        settings.rediscovery_interval_s
        if valued.origin == "builtin"
        else int(valued.value or 0) * 3600
    )
    if seconds <= 0:
        return "solo bajo demanda"
    return f"{seconds // 3600} h" if seconds % 3600 == 0 else f"{seconds} s"


async def _bgp_peers(db: DB, node_id: int) -> list[dict[str, Any]]:
    """BGP neighbours the discovery found on this node, with how each one is monitored."""
    from ztnms.core import monitor_choice

    res = await db.execute(
        select(CatalogItem, MonitoredItem, NodeComponent)
        .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .outerjoin(NodeComponent, NodeComponent.id == CatalogItem.component_id)
        .where(
            CatalogItem.node_id == node_id,
            CatalogItem.metric_key == "bgp.peer_state",
            CatalogItem.gone_at.is_(None),
        )
        .order_by(CatalogItem.instance)
    )
    out = []
    for item, mon, comp in res:
        state = monitor_choice.item_state(mon)
        out.append({
            "ip": item.instance,
            "remote_as": (comp.attrs or {}).get("remote_as") if comp else None,
            "category": item.category,
            "state": state,
            "label": monitor_choice.STATE_LABELS[state],
            "value": mon.last_text if mon and state == "measuring" else None,
        })  # fmt: skip
    return out


@router.get("/nodes/{node_id}")
async def node_detail(request: Request, db: DB, info: Viewer, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    site = await db.get(Site, node.site_id)
    found = await inv.effective_credential(
        db, node_cred_id=node.snmp_credential_id, site_id=node.site_id, role=node.role
    )
    eff_policy = await pol.effective_policy(db, node, get_state(request).settings)
    effective = (
        {"name": found[0].name, "version": found[0].version, "source": found[1]} if found else None
    )
    manuals = None
    if node.vendor:
        from ztnms.core.doc_search import SearchFilter, count_for

        flt = SearchFilter(vendor=node.vendor, family=node.family or "")
        manuals = {"count": await count_for(db, flt), "query": urlencode(flt.as_params())}
    return render(
        request,
        "inventory/node.html",
        info,
        manuals=manuals,
        status_tiles=await node_status.status_tiles(db, node_id),
        next_snmp=await next_snmp_release(
            db, node, get_state(request).settings, eff_policy, now=datetime.now(UTC)
        ),
        availability_interval=get_state(request).settings.status_check_s,
        hk_state=(await ssh_hostkeys.states(db, [node_id])).get(node_id),
        **await _console_ctx(request, db, node),
        is_admin=UserRole(info.user.role).at_least(
            get_state(request).permissions.get("cli.manage", UserRole.ADMIN)
        ),
        **await _rediscover_ctx(request, db, node),
        **(await _edit_ctx(db, node) if _can(request, info, "core.inventory.edit") else {}),
        **await _interfaces_ctx(db, node_id, request.query_params.get("ifilter", "")),
        node=node,
        site=site,
        pop_types=await pops.type_codes(db),
        site_cli_credentials=list(
            (await db.execute(select(CliCredential).order_by(CliCredential.name))).scalars()
        ),
        site_chain=await pool.chain(db, "site", node.site_id),
        site_cli_methods=list(inv.CliMethod),
        site_credentials=await credential_choices(db),
        effective=effective,
        policy=eff_policy,
        catalog_counts=await catalog_counts(db, node_id),
        bgp_peers=await _bgp_peers(db, node_id),
        can_choose=_can(request, info, "core.catalog.manage"),
        categories=list(pol.Category),
        rediscovery_text=_rediscovery_text(eff_policy, get_state(request).settings),
        policy_fields=pol.FIELD_LABELS,
        fp=(node.attrs or {}).get("fingerprint", {}),
        snmp=(node.attrs or {}).get("snmp", {}),
        modules_active={
            "cli": _module_active(request, "cli"),
            "topology": _module_active(request, "topology"),
        },
        can_edit=_can(request, info, "core.inventory.edit"),
        can_identify=_module_active(request, "discovery")
        and _can(request, info, "core.inventory.edit"),
        **await _pipeline_ctx(request, db, node_id),
    )


async def _line_mismatch(db: DB, node: Node, server: Any) -> dict[str, Any] | None:
    """The last answer of the node's CURRENT line, when it was another device: a later session
    that proved the identity clears it; a busy or unreachable line says nothing either way."""
    from ztnms.core.models import NodeDiagnosis

    if server is None or node.console_port is None:
        return None
    rows = await db.execute(
        select(NodeDiagnosis.attempts)
        .where(NodeDiagnosis.node_id == node.id, NodeDiagnosis.status == "done")
        .order_by(NodeDiagnosis.finished_at.desc())
        .limit(20)
    )
    for (attempts,) in rows.all():
        safe = next((a for a in attempts or [] if a.get("route") == "safe"), None)
        if safe is None or safe.get("outcome") not in ("ok", "identity_mismatch"):
            continue
        found: dict[str, Any] | None = safe.get("identity")
        if found and (
            (found.get("host"), found.get("method"), found.get("port"))
            == (server.host, server.method, node.console_port)
        ):
            # a later session of any kind (the chat's single reading) may have proven the line
            proven = (node.attrs or {}).get("console_identity") or {}
            later = (proven.get("host"), proven.get("method"), proven.get("line")) == (
                server.host, server.method, node.console_port,
            )  # fmt: skip
            if later and datetime.fromisoformat(proven["at"]) > datetime.fromisoformat(found["at"]):
                return None
            return found
        return None
    return None


def _still_proven(seen: dict[str, Any] | None, node: Node, server: Any) -> bool:
    """A past verification is shown only while it speaks of this server, line and expected name."""
    from ztnms.modules.cli.console import expected_names, names_match

    if not seen or server is None:
        return False
    # a record without the address (older version) cannot prove which line it was
    proved = (seen.get("host"), seen.get("method"), seen.get("line"))
    return proved == (server.host, server.method, node.console_port) and (
        names_match(str(seen.get("prompt", "")), expected_names(node))
    )


async def _console_ctx(request: Request, db: DB, node: Node) -> dict[str, Any]:
    """The SAFE console card of the node's page: its line, protocol and when its identity was last
    verified (the prompt carrying the node's name, and the accepted SSH key of the line)."""
    if not _module_active(request, "cli"):
        return {"console": None}
    from ztnms.core import console as console_inv
    from ztnms.core.models import CliCredential, ConsoleServer, SshHostKey

    servers = list((await db.execute(select(ConsoleServer).order_by(ConsoleServer.name))).scalars())
    current = next((s for s in servers if s.id == node.console_server_id), None)
    key = None
    if current is not None and current.method == "ssh" and node.console_port:
        key = (
            await db.execute(
                select(SshHostKey)
                .where(
                    SshHostKey.node_id == node.id,
                    SshHostKey.scope == "console",
                    SshHostKey.port == node.console_port,
                    SshHostKey.state == "trusted",
                )
                .order_by(SshHostKey.verified_at.desc().nulls_last())
                .limit(1)
            )
        ).scalar_one_or_none()
    seen = (node.attrs or {}).get("console_identity")
    return {
        "console": {
            "servers": servers,
            "current": current,
            "credentials": list(
                (await db.execute(select(CliCredential).order_by(CliCredential.name))).scalars()
            ),
            "port": node.console_port,
            "shared": await console_inv.holders(
                db, current.host, node.console_port, except_node=node.id
            )
            if current is not None and node.console_port
            else [],
            "mismatch": await _line_mismatch(db, node, current),
            "seen": seen if _still_proven(seen, node, current) else None,
            "past": seen if seen and not _still_proven(seen, node, current) else None,
            "key": key,
        },
        "console_error": request.query_params.get("console_error", "")[:200],
    }


async def _pipeline_ctx(request: Request, db: DB, node_id: int) -> dict[str, Any]:
    stages = get_state(request).modules.pipeline_stages
    rows = await pipeline.node_stages(db, node_id)
    return {
        "stages": stages,
        "stage_rows": rows,
        "pipeline_busy": any(r.status in pipeline.ACTIVE for r in rows.values()),
    }


@router.get("/nodes/{node_id}/pipeline")
async def node_pipeline(request: Request, db: DB, info: Viewer, node_id: int) -> Response:
    """HTMX partial: stage table, refreshed while something is pending or running."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    return render(
        request,
        "inventory/_pipeline.html",
        info,
        node=node,
        can_edit=_can(request, info, "core.inventory.edit"),
        **await _pipeline_ctx(request, db, node_id),
    )


async def _rediscover_ctx(
    request: Request, db: DB, node: Node, was: bool = False
) -> dict[str, Any]:
    stages = get_state(request).modules.pipeline_stages
    rows = await pipeline.node_stages(db, node.id)
    running = [s.label for s in stages if s.name in rows and rows[s.name].status in pipeline.ACTIVE]
    done = [r.finished_at for r in rows.values() if r.finished_at is not None]
    return {
        "rd_busy": bool(running),
        "rd_stage": running[0] if running else "",
        "rd_failed": any(r.status in ("failed", "blocked") for r in rows.values()),
        "rd_last": max(done) if done else None,
        "rd_has_stages": bool(stages),
        "rd_was_busy": was,
    }


@router.get("/nodes/{node_id}/rediscover")
async def node_rediscover_state(
    request: Request, db: DB, info: Viewer, node_id: int, was: int = 0
) -> Response:
    """HTMX poll of the "Re-descubrir" button: spinner while the node's stages are pending or
    running; when they finish after a run this page started (``was=1``) the page reloads."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    ctx = await _rediscover_ctx(request, db, node, bool(was))
    resp = render(
        request,
        "inventory/_rediscover.html",
        info,
        node=node,
        can_identify=_module_active(request, "discovery")
        and _can(request, info, "core.inventory.edit"),
        **ctx,
    )
    if was and not ctx["rd_busy"]:
        resp.headers["HX-Refresh"] = "true"  # finished: show the new data without a manual reload
    return resp


@router.post("/nodes/{node_id}/rediscover", dependencies=[CSRF])
async def node_rediscover(request: Request, db: DB, info: Editor, node_id: int) -> Response:
    """Queue a full re-discovery now (identify + everything that depends on it). A run that is
    already pending or running is not queued twice."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    stages = get_state(request).modules.pipeline_stages
    ctx = await _rediscover_ctx(request, db, node)
    queued: list[str] = []
    if stages and not ctx["rd_busy"]:
        queued = await pipeline.enqueue(db, node.id, stages, only=["identify"])
        await audit_action(
            request,
            db,
            "node.identify",
            object_type="node",
            object_id=node.id,
            summary=f"Nodo {node.mgmt_ip}: re-descubrimiento en cola ({', '.join(queued)})",
        )
        await db.commit()
    ctx = await _rediscover_ctx(request, db, node, was=bool(queued) or ctx["rd_busy"])
    if request.headers.get("HX-Request") != "true":
        return RedirectResponse(f"/inventory/nodes/{node_id}?queued=1", status_code=303)
    return render(
        request,
        "inventory/_rediscover.html",
        info,
        node=node,
        can_identify=_module_active(request, "discovery")
        and _can(request, info, "core.inventory.edit"),
        **ctx,
    )


@router.post("/nodes/{node_id}/pipeline/retry", dependencies=[CSRF])
async def node_pipeline_retry(request: Request, db: DB, info: Editor, node_id: int) -> Response:
    """Retry one stage (and the stages that depend on it) or the whole pipeline."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    stage = (await _form(request)).get("stage", "all")
    stages = get_state(request).modules.pipeline_stages
    if stage != "all" and stage not in {s.name for s in stages}:
        raise HTTPException(400, "Etapa desconocida.")
    queued = await pipeline.enqueue(db, node_id, stages, only=None if stage == "all" else [stage])
    await audit_action(
        request,
        db,
        "node.pipeline_retry",
        object_type="node",
        object_id=node_id,
        summary=f"Nodo {node.mgmt_ip}: reintento de {', '.join(queued) or 'nada'}",
    )
    await db.commit()
    return RedirectResponse(f"/inventory/nodes/{node_id}?queued=1", status_code=303)


# --- deletion of nodes and POPs (piece A) ---------------------------------------------------------


def _confirm_ok(impact: deletion.Impact, typed: str) -> bool:
    return not impact.needs_typing or typed.strip() == str(impact.nodes)


async def _audit_nodes_deleted(
    request: Request, db: DB, nodes: list[Node], *, action: str, how: str
) -> None:
    for node in nodes:
        await audit_action(
            request,
            db,
            action,
            object_type="node",
            object_id=node.id,
            summary=f"Nodo {node.mgmt_ip} ({node.sys_name or 'sin nombre'}) eliminado{how}",
            before=snap_node(node),
        )


async def _load_nodes(db: DB, ids: list[int]) -> list[Node]:
    return list((await db.execute(select(Node).where(Node.id.in_(ids)))).scalars())


def _ids(form: Any) -> list[int]:
    return sorted({int(v) for v in form.getlist("node_ids") if str(v).isdigit()})


def _site_ids(form: Any, name: str = "site_ids") -> list[int]:
    return sorted({int(v) for v in form.getlist(name) if str(v).isdigit()})


async def _delete_pops_audited(
    request: Request, db: DB, site_ids: list[int], *, how: str, protect_config: bool = False
) -> deletion.PopsResult:
    """Check each POP again and delete the ones that are free to go (the same ``delete_pop`` the
    individual deletion uses); one ``site.delete`` audit entry per POP deleted."""
    snaps = {
        s.id: snap_site(s)
        for s in (await db.execute(select(Site).where(Site.id.in_(site_ids)))).scalars()
    }
    result = await deletion.delete_pops(db, site_ids, protect_config=protect_config)
    for rv in result.deleted:
        await audit_action(
            request,
            db,
            "site.delete",
            object_type="site",
            object_id=rv.site_id,
            summary=f"POP {rv.label} borrado{how}",
            before=snaps.get(rv.site_id),
        )
    return result


_POP_BULK_CAP = (
    2000  # the «all the empty ones of this filter» button never reaches further than this
)


@router.get("/nodes/{node_id}/delete")
async def node_delete_confirm(request: Request, db: DB, info: Editor, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    return render(
        request,
        "inventory/delete_confirm.html",
        info,
        title=f"Borrar el nodo {node.mgmt_ip}",
        impact=await deletion.impact(db, [node_id]),
        action=f"/inventory/nodes/{node_id}/delete",
        ids=[],
        back=f"/inventory/nodes/{node_id}",
    )


@router.post("/nodes/{node_id}/delete", dependencies=[CSRF])
async def node_delete(request: Request, db: DB, info: Editor, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    try:
        await _audit_nodes_deleted(request, db, [node], action="node.delete", how="")
        emptied = await deletion.pops_left_empty(db, [node_id])
        await deletion.delete_nodes(db, [node_id])
    except deletion.DeletionError as exc:
        raise HTTPException(409, str(exc)) from None
    cleaned = await _delete_pops_audited(
        request, db, emptied, how=" (quedó vacío al borrar el nodo)", protect_config=True
    )
    await db.commit()
    log.info("node_deleted", by=info.user.id, node_id=node_id, sites=len(cleaned.deleted))
    return RedirectResponse("/inventory/nodes?deleted=1", status_code=303)


@router.post("/nodes/move/preview", dependencies=[CSRF])
async def nodes_move_preview(request: Request, db: DB, info: Editor) -> Response:
    """«Cambiar de sitio los seleccionados»: what it involves, before doing it."""
    form = await request.form()
    ids = _ids(form)
    code = str(form.get("nemonico") or "")
    if not ids:
        return RedirectResponse("/inventory/nodes", status_code=303)
    try:
        plan = await node_sites.preview_move(db, ids, code)
    except pops.PopError as exc:
        return RedirectResponse(
            f"/inventory/nodes?move_error={quote(str(exc)[:200])}", status_code=303
        )
    return render(
        request, "inventory/nodes_move_confirm.html", info, ids=ids, count=len(ids),
        nemonico=plan["nemonico"], target=plan["target"], reviews=plan["reviews"],
    )  # fmt: skip


@router.post("/nodes/move", dependencies=[CSRF])
async def nodes_move(request: Request, db: DB, info: Editor) -> Response:
    form = await request.form()
    ids = _ids(form)
    code = str(form.get("nemonico") or "")
    if not ids:
        return RedirectResponse("/inventory/nodes", status_code=303)
    snaps = {
        s.id: snap_site(s)
        for s in (
            await db.execute(
                select(Site).join(Node, Node.site_id == Site.id).where(Node.id.in_(ids))
            )
        ).scalars()
    }
    nodes = await _load_nodes(db, ids)
    try:
        result = await node_sites.move_nodes(db, ids, code)
    except pops.PopError as exc:
        await db.rollback()
        return RedirectResponse(
            f"/inventory/nodes?move_error={quote(str(exc)[:200])}", status_code=303
        )
    for node in nodes:
        await audit_action(
            request, db, "node.move", object_type="node", object_id=node.id,
            summary=f"Nodo {node.mgmt_ip} movido al sitio {result.label}",
        )  # fmt: skip
    for rv in result.cleaned.deleted:
        await audit_action(
            request, db, "site.delete", object_type="site", object_id=rv.site_id,
            summary=f"Sitio {rv.label} borrado (quedó vacío al mover nodos)",
            before=snaps.get(rv.site_id),
        )  # fmt: skip
    await db.commit()
    log.info("nodes_moved", by=info.user.id, count=result.moved, site=result.label)
    return render(
        request, "inventory/move_result.html", info, result=result, back="/inventory/nodes"
    )


@router.post("/nodes/delete/preview", dependencies=[CSRF])
async def nodes_delete_preview(request: Request, db: DB, info: AdminOnly) -> Response:
    form = await request.form()
    ids = _ids(form)
    if not ids:
        return RedirectResponse("/inventory/nodes", status_code=303)
    empty_ids = await deletion.pops_left_empty(db, ids)
    return render(
        request,
        "inventory/delete_confirm.html",
        info,
        title=f"Borrar {len(ids)} nodos",
        impact=await deletion.impact(db, ids),
        action="/inventory/nodes/delete",
        ids=ids,
        back="/inventory/nodes",
        empty_pops=await deletion.review_pops(db, empty_ids, leaving=ids, protect_config=True),
    )


@router.post("/nodes/delete", dependencies=[CSRF])
async def nodes_delete(request: Request, db: DB, info: AdminOnly) -> Response:
    form = await request.form()
    ids = _ids(form)
    impact = await deletion.impact(db, ids)
    if not ids or not _confirm_ok(impact, str(form.get("confirm") or "")):
        raise HTTPException(422, f"Escriba {impact.nodes} para confirmar el borrado.")
    nodes = await _load_nodes(db, ids)
    try:
        await _audit_nodes_deleted(
            request, db, nodes, action="node.delete", how=" (borrado masivo)"
        )
        n = await deletion.delete_nodes(db, ids)
    except deletion.DeletionError as exc:
        raise HTTPException(409, str(exc)) from None
    chosen = _site_ids(form, "pop_ids") if form.get("also_pops") == "1" else []
    popres = await _delete_pops_audited(
        request, db, chosen, how=" (quedó vacío al borrar nodos)", protect_config=True
    )
    await db.commit()
    log.info("nodes_deleted", by=info.user.id, count=n, pops=len(popres.deleted))
    if not chosen:
        return RedirectResponse(f"/inventory/nodes?deleted={n}", status_code=303)
    # the operator asked for the empty POPs too: say which went and which need a review
    return render(
        request, "inventory/delete_result.html", info, nodes_deleted=n, result=popres,
        back="/inventory/nodes",
    )  # fmt: skip


@router.post("/pops/delete/preview", dependencies=[CSRF])
async def pops_delete_preview(request: Request, db: DB, info: AdminOnly) -> Response:
    form = await request.form()
    if form.get("scope") == "all_empty":  # every empty POP of the current filter, all pages
        found = await pops.list_pops(
            db, q=str(form.get("q") or ""), tipo=str(form.get("tipo") or ""), empty=True,
            per_page=500,
        )  # fmt: skip
        ids = [s.id for s, _n in found.rows]
        page = 2
        while len(ids) < min(found.total, _POP_BULK_CAP):
            more = await pops.list_pops(
                db, q=str(form.get("q") or ""), tipo=str(form.get("tipo") or ""), empty=True,
                page=page, per_page=500,
            )  # fmt: skip
            ids += [s.id for s, _n in more.rows]
            page += 1
    else:
        ids = _site_ids(form)
    if not ids:
        return RedirectResponse("/inventory/pops", status_code=303)
    reviews = await deletion.review_pops(db, ids)
    return render(
        request,
        "inventory/pops_delete_confirm.html",
        info,
        reviews=reviews,
        free=[r for r in reviews if r.deletable],
        held=[r for r in reviews if not r.deletable],
        ids=[r.site_id for r in reviews],
        back="/inventory/pops",
    )


@router.post("/pops/delete", dependencies=[CSRF])
async def pops_delete(request: Request, db: DB, info: AdminOnly) -> Response:
    form = await request.form()
    ids = _site_ids(form)
    if not ids:
        return RedirectResponse("/inventory/pops", status_code=303)
    result = await _delete_pops_audited(request, db, ids, how=" (borrado masivo de POPs)")
    await db.commit()
    log.info("pops_deleted", by=info.user.id, deleted=len(result.deleted), held=len(result.skipped))
    return render(
        request, "inventory/delete_result.html", info, nodes_deleted=None, result=result,
        back="/inventory/pops",
    )  # fmt: skip


@router.get("/pops/{site_id}/delete")
async def pop_delete_confirm(request: Request, db: DB, info: AdminOnly, site_id: int) -> Response:
    site = await db.get(Site, site_id)
    if site is None:
        raise HTTPException(404, "POP no encontrado.")
    ids = await deletion.pop_node_ids(db, site_id)
    others = list(
        (
            await db.execute(
                select(Site)
                .where(Site.id != site_id)
                .order_by(Site.nemonico.nulls_last(), Site.name)
            )
        ).scalars()
    )
    return render(
        request,
        "inventory/delete_confirm.html",
        info,
        title=f"Borrar el POP {site.nemonico or site.name}",
        impact=await deletion.impact(db, ids),
        action=f"/inventory/pops/{site_id}/delete",
        ids=ids,  # the nodes the operator is shown: the delete accepts only these (A8-03)
        pop=site,
        other_pops=others,
        back="/inventory/pops",
    )


@router.post("/pops/{site_id}/delete", dependencies=[CSRF])
async def pop_delete(request: Request, db: DB, info: AdminOnly, site_id: int) -> Response:
    site = await db.get(Site, site_id)
    if site is None:
        raise HTTPException(404, "POP no encontrado.")
    form = await request.form()
    with_nodes = form.get("mode") == "delete"
    ids = await deletion.pop_node_ids(db, site_id)
    shown = {int(str(v)) for v in form.getlist("node_ids") if str(v).isdigit()}
    if with_nodes and shown != set(ids):
        raise HTTPException(
            409,
            "Los nodos del POP cambiaron desde la confirmación: "
            "revise el impacto y confirme otra vez.",
        )
    impact = await deletion.impact(db, ids if with_nodes else [])
    if with_nodes and not _confirm_ok(impact, str(form.get("confirm") or "")):
        raise HTTPException(422, f"Escriba {impact.nodes} para confirmar el borrado.")
    move_to = int(str(form.get("move_to"))) if str(form.get("move_to") or "").isdigit() else None
    snap = snap_site(site)
    label = site.nemonico or site.name
    nodes = await _load_nodes(db, ids) if with_nodes else []
    try:
        await _audit_nodes_deleted(
            request, db, nodes, action="node.delete", how=f" (borrado del POP {label})"
        )
        moved, deleted = await deletion.delete_pop(
            db, site, move_to=move_to, with_nodes=with_nodes, confirmed=sorted(shown)
        )
    except deletion.DeletionError as exc:
        raise HTTPException(409, str(exc)) from None
    await audit_action(
        request,
        db,
        "site.delete",
        object_type="site",
        object_id=site_id,
        summary=f"POP {label} borrado ({moved} nodos movidos, {deleted} borrados)",
        before=snap,
    )
    await db.commit()
    return RedirectResponse("/inventory/pops?deleted=1", status_code=303)
