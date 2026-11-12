"""Policy pages (ARCHITECTURE 4.8): global, per site, per role and per node, all audited."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from ztnms.core import auth
from ztnms.core import inventory as inv
from ztnms.core import policy as pol
from ztnms.core.logging import get_logger
from ztnms.core.models import Node, Policy, Site, SnmpCredential
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

router = APIRouter(prefix="/inventory/policies")
log = get_logger("ztnms.policies")
Manager = Annotated[auth.SessionInfo, Depends(require_permission("core.policies.manage"))]


def _target(scope: pol.Scope, key: str) -> dict[str, Any]:
    if scope is pol.Scope.GLOBAL:
        return {}
    if scope is pol.Scope.ROLE:
        try:
            return {"role": inv.NodeRole(key).value}
        except ValueError:
            raise HTTPException(404, "Rol desconocido.") from None
    if not key.isdigit():
        raise HTTPException(404, "Destino inválido.")
    return {"site_id": int(key)} if scope is pol.Scope.SITE else {"node_id": int(key)}


async def _target_label(db: DB, scope: pol.Scope, target: dict[str, Any]) -> str:
    if scope is pol.Scope.GLOBAL:
        return "Política global"
    if scope is pol.Scope.ROLE:
        return f"Rol {target['role']}"
    if scope is pol.Scope.SITE:
        site = await db.get(Site, target["site_id"])
        if site is None:
            raise HTTPException(404, "Sitio no encontrado.")
        return f"Sitio {site.name}"
    node = await db.get(Node, target["node_id"])
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    return f"Nodo {node.sys_name or node.mgmt_ip}"


@router.get("")
async def policies(request: Request, db: DB, info: Manager) -> Response:
    rows = list((await db.execute(select(Policy).order_by(Policy.scope, Policy.id))).scalars())
    sites = {s.id: s.name for s in (await db.execute(select(Site))).scalars()}
    node_ids = [p.node_id for p in rows if p.node_id]
    nodes = (
        {
            n.id: n.sys_name or str(n.mgmt_ip)
            for n in (await db.execute(select(Node).where(Node.id.in_(node_ids)))).scalars()
        }
        if node_ids
        else {}
    )
    return render(
        request,
        "policies.html",
        info,
        rows=rows,
        sites=sites,
        nodes=nodes,
        roles=list(inv.NodeRole),
        labels=pol.FIELD_LABELS,
        builtin=pol.BUILTIN,
        ceilings=pol.ceilings(get_state(request).settings),
        conservative=pol.CONSERVATIVE_FIRST_RUN,
    )


@router.get("/{scope}/{key}")
async def edit(request: Request, db: DB, info: Manager, scope: str, key: str) -> Response:
    sc = _scope(scope)
    target = _target(sc, key)
    current = await pol.get_policy(db, sc, **target)
    return await _form(request, db, info, sc, key, target, (current.settings if current else {}))


def _scope(value: str) -> pol.Scope:
    try:
        return pol.Scope(value)
    except ValueError:
        raise HTTPException(404, "Alcance desconocido.") from None


async def _form(
    request: Request,
    db: DB,
    info: auth.SessionInfo,
    sc: pol.Scope,
    key: str,
    target: dict[str, Any],
    values: dict[str, Any],
    *,
    error: str | None = None,
    status_code: int = 200,
) -> Response:
    creds = list((await db.execute(select(SnmpCredential).order_by(SnmpCredential.name))).scalars())
    groups: dict[str, list[tuple[str, str, str]]] = {}
    for name, (group, label, help_) in pol.FIELD_LABELS.items():
        if sc in (pol.Scope.SITE, pol.Scope.NODE, pol.Scope.GLOBAL) and name in pol.ACCESS_FIELDS:
            continue  # stored elsewhere: site/node edit pages and the default credential
        groups.setdefault(group, []).append((name, label, help_))
    return render(
        request,
        "policy_edit.html",
        info,
        scope=sc,
        key=key,
        title=await _target_label(db, sc, target),
        values=values,
        groups=groups,
        credentials=creds,
        modes=list(pol.CatalogMode),
        ceilings=pol.ceilings(get_state(request).settings),
        conservative=pol.CONSERVATIVE_FIRST_RUN,
        error=error,
        status_code=status_code,
    )


@router.post("/{scope}/{key}", dependencies=[CSRF])
async def save(request: Request, db: DB, info: Manager, scope: str, key: str) -> Response:
    sc = _scope(scope)
    target = _target(sc, key)
    title = await _target_label(db, sc, target)
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    try:
        data = pol.form_to_settings(form)
    except ValueError:
        return await _form(
            request,
            db,
            info,
            sc,
            key,
            target,
            form,
            error="Valor numérico inválido.",
            status_code=400,
        )
    current = await pol.get_policy(db, sc, **target)
    before = dict(current.settings) if current else {}
    try:
        async with db.begin_nested():
            saved = await pol.save_policy(db, sc, data, user_id=info.user.id, **target)
    except pol.PolicyError as exc:
        return await _form(
            request, db, info, sc, key, target, data, error=str(exc), status_code=400
        )
    await audit_action(
        request,
        db,
        "policy.save",
        object_type="policy",
        object_id=saved.id,
        summary=f"Política guardada: {title}",
        before={"scope": sc.value, **target, "settings": before},
        after={"scope": sc.value, **target, "settings": dict(saved.settings)},
    )
    await db.commit()
    log.info("policy_saved", by=info.user.id, scope=sc.value, policy_id=saved.id)
    return RedirectResponse("/inventory/policies?saved=1", status_code=303)


@router.post("/{scope}/{key}/delete", dependencies=[CSRF])
async def delete(request: Request, db: DB, info: Manager, scope: str, key: str) -> Response:
    sc = _scope(scope)
    target = _target(sc, key)
    title = await _target_label(db, sc, target)
    current = await pol.get_policy(db, sc, **target)
    if current is None:
        raise HTTPException(404, "No hay política para borrar.")
    await audit_action(
        request,
        db,
        "policy.delete",
        object_type="policy",
        object_id=current.id,
        summary=f"Política borrada: {title} (vuelve a heredar)",
        before={"scope": sc.value, **target, "settings": dict(current.settings)},
    )
    await db.delete(current)
    await db.commit()
    return RedirectResponse("/inventory/policies?deleted=1", status_code=303)
