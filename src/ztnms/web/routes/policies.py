"""Policy pages (ARCHITECTURE 4.8): global, per site, per role and per node, all audited."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from ztnms.core import auth, weekly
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
    return f"Nodo {node.label}"


@router.get("")
async def policies(request: Request, db: DB, info: Manager) -> Response:
    rows = list((await db.execute(select(Policy).order_by(Policy.scope, Policy.id))).scalars())
    sites = {s.id: s.name for s in (await db.execute(select(Site))).scalars()}
    node_ids = [p.node_id for p in rows if p.node_id]
    nodes = (
        {
            n.id: n.label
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
    if sc is pol.Scope.NODE:
        return await _node_page(request, db, info, target["node_id"])
    current = await pol.get_policy(db, sc, **target)
    return await _form(request, db, info, sc, key, target, (current.settings if current else {}))


def _scope(value: str) -> pol.Scope:
    try:
        return pol.Scope(value)
    except ValueError:
        raise HTTPException(404, "Alcance desconocido.") from None


PREVIEW_FIELDS = weekly.FIELDS | {k for k in pol.FIELD_LABELS if k.startswith("interval_")}


async def _preview(
    db: DB, scope: pol.Scope, target: dict[str, Any], proposed: dict[str, Any]
) -> dict[str, Any]:
    key = (scope.value, next(iter(target.values()), None))
    policies = await db.scalars(select(Policy))
    before = {pol.scope_key(p): p.settings for p in policies}
    after = {**before, key: proposed}
    query = (
        select(
            Node.id,
            Node.site_id,
            Node.role,
            Node.display_name,
            Node.mgmt_ip,
            Node.vendor,
            Node.attrs,
        )
        .where(Node.origin != "internal")
        .order_by(Node.id)
    )
    for column, value in target.items():
        query = query.where((Node.id if column == "node_id" else getattr(Node, column)) == value)
    nodes = (await db.execute(query)).all()
    now = datetime.now(UTC)
    openings: dict[str, str] = {}
    examples: list[tuple[str, list[tuple[Any, ...]]]] = []
    changed = 0
    fields = sorted(PREVIEW_FIELDS & (before.get(key, {}).keys() | proposed.keys()))
    from ztnms.core import monpolicy

    named = await monpolicy.collection_layers(db)
    for nid, sid, role, label, ip, vendor, attrs in nodes:
        layer = monpolicy.linked_windows(
            named, nid, sid, role, vendor, (attrs or {}).get("import_batch")
        )
        before[("named", nid)] = layer
        after[("named", nid)] = layer
        changes = []
        for name in fields:
            old_origin, old = pol.inherited_value(before, nid, sid, role, name)
            origin, value = pol.inherited_value(after, nid, sid, role, name)
            if (old_origin, old) == (origin, value):
                continue
            next_time = "sin ventana"
            if name in weekly.FIELDS and value and value != "siempre":
                if value not in openings:
                    window = weekly.parse(value)
                    if window is not None:
                        openings[value] = (
                            window.next_open(now)
                            .astimezone(window.zone)
                            .isoformat(timespec="minutes")
                        )
                next_time = openings[value]
            elif name.startswith("interval_") and value:
                next_time = (now + timedelta(seconds=value)).isoformat(timespec="minutes")
            changes.append((pol.FIELD_LABELS[name][1], old, old_origin, value, origin, next_time))
        if changes:
            changed += 1
            if len(examples) < 5:
                examples.append((label or str(ip), changes))
    return {"nodes": len(nodes), "changed": changed, "examples": examples}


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
    preview: dict[str, Any] | None = None,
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
        preview=preview,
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
    if "preview" in form:
        try:
            proposed = pol.parse_settings(data).explicit()
        except pol.PolicyError as exc:
            return await _form(
                request, db, info, sc, key, target, data, error=str(exc), status_code=400
            )
        return await _form(
            request,
            db,
            info,
            sc,
            key,
            target,
            data,
            preview=await _preview(db, sc, target, proposed),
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


# --- the policy of ONE node: a yes/no per item, saved at once as a node override ------------

ORIGIN_TEXT = {
    "builtin": "de fábrica",
    "env": "techo del servidor",
    "global": "la política global",
    "site": "la política del sitio",
    "role": "la política del rol",
    "named": "la política guardada vinculada",
    "default": "el valor por defecto",
}
NODE_SECTIONS = (
    (
        "Discovery",
        "Discovery: qué se revisa en este equipo cuando se agrega o se vuelve a "
        "descubrir. Marcado = se revisa; desmarcado = se salta.",
    ),
    (
        "Frecuencias",
        "Frecuencias: cada cuánto se vuelve a descubrir el equipo y se refresca su "
        "topología (en horas).",
    ),
    ("Horarios", "Días 1 a 7 (lunes a domingo). Siempre anula una ventana heredada."),
    (
        "Catálogo",
        "Catálogo: si los ítems recomendados se activan solos y cada cuántos segundos se "
        "mide cada categoría.",
    ),
)
BUDGET_FIELDS = tuple(n for n, (g, _l, _h) in pol.FIELD_LABELS.items() if g == "Presupuesto")


def _kind(name: str) -> str:
    if name in weekly.FIELDS:
        return "window"
    if name.startswith("discover_"):
        return "bool"
    return "select" if name == "catalog_mode" else "number"


def _row(
    name: str, eff: pol.EffectivePolicy, own: dict[str, Any], ceilings: dict[str, int],
    *, error: str | None = None, raw: str | None = None,
) -> dict[str, Any]:  # fmt: skip
    _group, label, help_ = pol.FIELD_LABELS[name]
    v = eff.values.get(name)
    return {
        "name": name,
        "label": label,
        "help": help_,
        "kind": _kind(name),
        "value": raw if raw is not None else (v.value if v else None),
        "overridden": name in own,
        "origin_text": ORIGIN_TEXT.get(v.origin, v.origin) if v else "sin valor propio",
        "clamped": bool(v and v.clamped),
        "ceiling": ceilings.get(name),
        "error": error,
    }


async def _node_state(
    request: Request, db: DB, node: Node
) -> tuple[pol.EffectivePolicy, dict[str, Any], dict[str, int]]:
    settings = get_state(request).settings
    eff = await pol.effective_policy(db, node, settings)
    own_row = await pol.get_policy(db, pol.Scope.NODE, node_id=node.id)
    return eff, dict(own_row.settings or {}) if own_row else {}, pol.ceilings(settings)


async def _node_page(
    request: Request, db: DB, info: auth.SessionInfo, node_id: int, *, error: str | None = None,
    status_code: int = 200,
) -> Response:  # fmt: skip
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    eff, own, ceilings = await _node_state(request, db, node)
    sections = []
    for group, intro in NODE_SECTIONS:
        names = [n for n, (g, _l, _h) in pol.FIELD_LABELS.items()
                 if g == group and n not in pol.ACCESS_FIELDS]  # fmt: skip
        sections.append((group, intro, [_row(n, eff, own, ceilings) for n in names]))
    budget = [_row(n, eff, own, ceilings) for n in BUDGET_FIELDS]
    return render(
        request, "policy_node.html", info, node=node, sections=sections, budget=budget,
        conservative=pol.CONSERVATIVE_FIRST_RUN, error=error,
        saved=request.query_params.get("saved"), status_code=status_code,
    )  # fmt: skip


def _change(node_id: int, before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    return {
        "before": {"node_id": node_id, "settings": before},
        "after": {"node_id": node_id, "settings": after},
    }


def _known_field(name: str) -> str:
    if name not in pol.FIELD_LABELS or name in pol.ACCESS_FIELDS:
        raise HTTPException(404, "Campo de política desconocido.")
    return name


def _node_only(scope: str, key: str) -> int:
    if scope != pol.Scope.NODE.value or not key.isdigit():
        raise HTTPException(404, "Solo la política de un nodo se edita campo por campo.")
    return int(key)


async def _field_response(
    request: Request, db: DB, info: auth.SessionInfo, node_id: int, name: str,
    *, error: str | None = None, raw: str | None = None,
    preview: dict[str, Any] | None = None,
) -> Response:  # fmt: skip
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    eff, own, ceilings = await _node_state(request, db, node)
    return render(
        request, "_policy_row.html", info, node=node,
        r=_row(name, eff, own, ceilings, error=error, raw=raw), preview=preview,
    )  # fmt: skip


@router.post("/{scope}/{key}/field/{name}", dependencies=[CSRF])
async def set_field(
    request: Request, db: DB, info: Manager, scope: str, key: str, name: str
) -> Response:
    """One item, saved at once as an override of THIS node (never a site/role/global change). An
    empty value is the same as «volver a heredar»."""
    node_id = _node_only(scope, key)
    _known_field(name)
    form = await request.form()
    values = [v for v in form.getlist("value") if isinstance(v, str)]
    raw = values[-1] if values else ""
    try:
        value = pol.parse_override(name, raw)
        if "preview" in form and name in PREVIEW_FIELDS:
            row = await pol.get_policy(db, pol.Scope.NODE, node_id=node_id)
            proposed = dict(row.settings) if row else {}
            proposed.pop(name, None)
            if value is not None:
                proposed[name] = value
            proposed = pol.parse_settings(proposed).explicit()
            preview = await _preview(db, pol.Scope.NODE, {"node_id": node_id}, proposed)
            return await _field_response(request, db, info, node_id, name, raw=raw, preview=preview)
        async with db.begin_nested():
            if value is None:
                before, after = await pol.clear_node_override(
                    db, node_id, name, user_id=info.user.id
                )
            else:
                before, after = await pol.set_node_override(
                    db, node_id, name, value, user_id=info.user.id
                )
    except pol.PolicyError as exc:
        return await _field_response(request, db, info, node_id, name, error=str(exc), raw=raw)
    label = pol.FIELD_LABELS[name][1]
    await audit_action(
        request, db, "policy.node_set", object_type="policy", object_id=node_id,
        summary=f"Nodo {node_id}: «{label}» = {value if value is not None else 'heredar'}",
        **_change(node_id, before, after),
    )  # fmt: skip
    await db.commit()
    return await _field_response(request, db, info, node_id, name)


@router.post("/{scope}/{key}/field/{name}/reset", dependencies=[CSRF])
async def reset_field(
    request: Request, db: DB, info: Manager, scope: str, key: str, name: str
) -> Response:
    """«Volver a heredar»: removes this node's override of one item."""
    node_id = _node_only(scope, key)
    _known_field(name)
    try:
        before, after = await pol.clear_node_override(db, node_id, name, user_id=info.user.id)
    except pol.PolicyError as exc:
        raise HTTPException(404, str(exc)) from None
    await audit_action(
        request, db, "policy.node_reset", object_type="policy", object_id=node_id,
        summary=f"Nodo {node_id}: «{pol.FIELD_LABELS[name][1]}» vuelve a heredar",
        **_change(node_id, before, after),
    )  # fmt: skip
    await db.commit()
    return await _field_response(request, db, info, node_id, name)


@router.post("/{scope}/{key}/budget", dependencies=[CSRF])
async def save_budget(request: Request, db: DB, info: Manager, scope: str, key: str) -> Response:
    """The budget keeps its own logic (ceilings of the server): one save for its fields; the rest
    of the node's overrides are not touched. An empty field inherits."""
    node_id = _node_only(scope, key)
    form = await request.form()
    current = await pol.get_policy(db, pol.Scope.NODE, node_id=node_id)
    before = dict(current.settings or {}) if current else {}
    after = {k: v for k, v in before.items() if k not in BUDGET_FIELDS}
    try:
        for name in BUDGET_FIELDS:
            raw = form.get(name)
            value = pol.parse_override(name, raw) if isinstance(raw, str) else None
            if value is not None:
                after[name] = value
        async with db.begin_nested():
            if after:
                await pol.save_policy(
                    db, pol.Scope.NODE, after, user_id=info.user.id, node_id=node_id
                )
            elif current is not None:
                await db.delete(current)
    except pol.PolicyError as exc:
        await db.rollback()
        return await _node_page(request, db, info, node_id, error=str(exc), status_code=400)
    await audit_action(
        request, db, "policy.node_budget", object_type="policy", object_id=node_id,
        summary=f"Nodo {node_id}: presupuesto de discovery",
        **_change(node_id, before, after),
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"/inventory/policies/node/{node_id}?saved=1", status_code=303)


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
