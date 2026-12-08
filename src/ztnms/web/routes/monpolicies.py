"""Monitoring policies (M10, ADR-043): list, create, edit, delete, and apply in bulk to a node,
a selection of nodes, a vendor, a POP or a role (with an optional saved binding). Everything that
changes data is audited. The "apply" dialog is an HTMX fragment with a preview of what it would
activate; nothing is activated before the operator confirms."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import select

from ztnms.core import auth, monitor_choice
from ztnms.core import monpolicy as mp
from ztnms.core import policy as pol
from ztnms.core.logging import get_logger
from ztnms.core.models import MonitoringPolicy, MonitoringPolicyBinding, Node
from ztnms.core.policy import Category
from ztnms.web.app import render
from ztnms.web.audit import actor, audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

router = APIRouter(prefix="/policies")
log = get_logger("ztnms.monpolicy")
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.view"))]
Manager = Annotated[auth.SessionInfo, Depends(require_permission("core.monpolicy.manage"))]
# Overriding a node's own policy is an admin action (same permission as editing it on its page).
NodePolicy = Annotated[auth.SessionInfo, Depends(require_permission("core.policies.manage"))]

SCOPE_LABELS = {
    "node": "este nodo",
    "nodes": "los nodos seleccionados",
    "vendor": "el vendor",
    "pop": "el sitio",
    "role": "el rol",
    "lote": "el lote de importación",
}
# The flags of a rule as they appear in the form (one checkbox each).
FLAGS = ("only_up", "only_traffic", "only_physical", "only_values")


def _rules_from_form(form: Any) -> list[dict[str, Any]]:
    """One rule per category ticked in the form."""
    return mp.rules_from_form(form)


async def _scope_nodes(
    db: DB, form_or_query: Any, info: auth.SessionInfo | None = None
) -> tuple[str, str, list[int]]:
    """(scope_type, scope_value, node ids) from a form or a query string. The scope «lote» is
    somebody's import: only its creator or an administrator may use it."""
    scope_type = str(form_or_query.get("scope_type") or "")
    scope_value = str(form_or_query.get("scope_value") or "")
    if scope_type == "lote" and info is not None:
        from ztnms.modules.discovery import ownership

        await ownership.own_batch(db, info, scope_value)
    try:
        if scope_type == "nodes":
            ids = [int(str(v)) for v in form_or_query.getlist("node_ids") if str(v).isdigit()]
            found = (
                await db.execute(select(Node.id).where(Node.id.in_(ids), Node.origin != "internal"))
                if ids
                else None
            )
            return scope_type, "", sorted(found.scalars()) if found else []
        return scope_type, scope_value, await mp.nodes_for_scope(db, scope_type, scope_value)
    except mp.MonPolicyError as exc:
        raise HTTPException(400, str(exc)) from exc


async def _policy(db: DB, policy_id: int) -> MonitoringPolicy:
    policy = await db.get(MonitoringPolicy, policy_id)
    if policy is None:
        raise HTTPException(404, "Política no encontrada.")
    return policy


def _snap(policy: MonitoringPolicy, rules: list[mp.RuleView]) -> dict[str, Any]:
    return {
        "name": policy.name,
        "collection": policy.collection,
        "rules": [
            {"category": r.category, "match": r.match.model_dump(), "interval_s": r.interval_s}
            for r in rules
        ],
    }


class _AsNodes:
    """A form or query string seen as scope_type=nodes (the node_ids are what is selected)."""

    def __init__(self, source: Any) -> None:
        self._src = source

    def get(self, key: str, default: Any = None) -> Any:
        return "nodes" if key == "scope_type" else self._src.get(key, default)

    def getlist(self, key: str) -> list[Any]:
        return list(self._src.getlist(key))


# --- «Activar/desactivar un ítem en los seleccionados»: node overrides, no saved policy -----


def _item_args(form_or_query: Any) -> tuple[str, bool]:
    item = str(form_or_query.get("item") or "")
    if item not in pol.DISCOVER_FIELDS:
        raise HTTPException(400, "Elija un ítem de Discovery.")
    value = str(form_or_query.get("value") or "")
    if value not in ("on", "off"):
        raise HTTPException(400, "Elija Activar o Desactivar.")
    return item, value == "on"


@router.get("/node-item/preview")
async def node_item_preview(request: Request, db: DB, info: NodePolicy) -> Response:
    """How many of the selected nodes would change, before confirming (read-only)."""
    q = request.query_params
    item, value = _item_args(q)
    _, _, ids = await _scope_nodes(db, _AsNodes(q))
    prev = await pol.preview_bulk_override(db, get_state(request).settings, ids, item, value)
    return render(
        request,
        "_policy_bulk_preview.html",
        info,
        prev=prev,
        label=pol.FIELD_LABELS[item][1],
        node_ids=ids,
    )


@router.post("/node-item/apply", dependencies=[CSRF])
async def node_item_apply(request: Request, db: DB, info: NodePolicy) -> Response:
    form = await request.form()
    item, value = _item_args(form)
    _, _, ids = await _scope_nodes(db, _AsNodes(form))
    written = await pol.apply_bulk_override(db, ids, item, value, user_id=info.user.id)
    label = pol.FIELD_LABELS[item][1]
    await audit_action(
        request,
        db,
        "policy.node_bulk",
        object_type="policy",
        summary=(
            f"«{label}» {'activado' if value else 'desactivado'} en {written} nodo(s) "
            "(anulación de nodo)"
        ),
        after={"item": item, "value": value, "nodes": len(ids), "written": written},
    )
    await db.commit()
    return RedirectResponse(f"/inventory/nodes?override_applied={written}", status_code=303)


@router.get("")
async def list_policies(request: Request, db: DB, info: Viewer) -> Response:
    policies = list(
        (await db.execute(select(MonitoringPolicy).order_by(MonitoringPolicy.name))).scalars()
    )
    rules: dict[int, list[mp.RuleView]] = {p.id: await mp.rules_of(db, p.id) for p in policies}
    bindings = (await db.execute(select(MonitoringPolicyBinding))).scalars().all()
    by_policy: dict[int, list[MonitoringPolicyBinding]] = {}
    for b in bindings:
        by_policy.setdefault(b.policy_id, []).append(b)
    return render(
        request,
        "monpolicies.html",
        info,
        policies=policies,
        rules=rules,
        bindings=by_policy,
        labels={c.value: c.label for c in Category},
        can_manage=_can(request, info),
        saved=request.query_params.get("saved", ""),
    )


def _can(request: Request, info: auth.SessionInfo) -> bool:
    from ztnms.core.roles import UserRole
    from ztnms.web.deps import get_state

    return UserRole(info.user.role).at_least(
        get_state(request).permissions["core.monpolicy.manage"]
    )


def _collection_from(form: Any) -> dict[str, str]:
    return {
        name: str(form.get(name) or "")
        for name in ("poll_window", "rediscovery_window")
        if name in form
    }


async def _form_page(
    request: Request,
    info: auth.SessionInfo,
    policy: MonitoringPolicy | None,
    db: DB,
    error: str = "",
    status_code: int = 200,
    **extra: Any,
) -> Response:
    rules = {r.category: r for r in await mp.rules_of(db, policy.id)} if policy else {}
    picker = request.query_params.get("picker") == "1"
    context = {
        "linked_nodes": await mp.bound_nodes(db, policy.id) if policy else [],
        "picker": picker,
        **extra,
    }
    if "rules" in context:
        rules = context.pop("rules")
    return render(
        request,
        "_monpolicy_form.html" if picker else "monpolicy_edit.html",
        info,
        policy=policy,
        rules=rules,
        categories=list(Category),
        error=error,
        status_code=status_code,
        **context,
    )


@router.get("/new")
async def new_policy(request: Request, db: DB, info: Manager) -> Response:
    return await _form_page(request, info, None, db)


@router.get("/apply")
async def apply_dialog(request: Request, db: DB, info: Manager) -> Response:
    """The "Aplicar política" dialog (HTMX fragment), opened from a node, a list or a POP."""
    q = request.query_params
    scope_type, scope_value, ids = await _scope_nodes(db, q, info)
    policies = list(
        (await db.execute(select(MonitoringPolicy).order_by(MonitoringPolicy.name))).scalars()
    )
    return render(
        request,
        "_monpolicy_apply.html",
        info,
        policies=policies,
        scope_type=scope_type,
        scope_value=scope_value,
        node_ids=ids if scope_type == "nodes" else [],
        scope_label=SCOPE_LABELS.get(scope_type, scope_type),
        nodes_in_scope=len(ids),
        can_bind=True,
        back=q.get("back", "/policies"),
    )


@router.get("/preview")
async def preview(request: Request, db: DB, info: Manager) -> Response:
    """How many items would be activated, before confirming (read-only)."""
    q = request.query_params
    pid = str(q.get("policy_id") or "")
    if not pid.isdigit():
        return render(request, "_monpolicy_preview.html", info, prev=None)
    policy = await _policy(db, int(pid))
    _, _, ids = await _scope_nodes(db, q, info)
    prev = await mp.preview(db, await mp.rules_of(db, policy.id), ids)
    return render(
        request,
        "_monpolicy_preview.html",
        info,
        prev=prev,
        windows=policy.collection,
        labels={c.value: c.label for c in Category},
    )


@router.post("/apply", dependencies=[CSRF])
async def apply(request: Request, db: DB, info: Manager) -> Response:
    form = await request.form()
    pid = str(form.get("policy_id") or "")
    if not pid.isdigit():
        raise HTTPException(400, "Elija una política.")
    policy = await _policy(db, int(pid))
    scope_type, scope_value, ids = await _scope_nodes(db, form, info)
    rules = await mp.rules_of(db, policy.id)
    bound = False
    if form.get("save_binding"):
        if scope_type in ("node", "nodes") and ids:
            stmt = (
                select(Node)
                .where(Node.id.in_(ids), Node.attrs["import_review"].as_boolean().is_(True))
                .order_by(Node.id)
                .with_for_update()
            )
            for node in await db.scalars(stmt):
                attrs = dict(node.attrs or {})
                if (
                    attrs.get("named_policy_selection")
                    and not attrs.get("import_batch")
                    and attrs.pop("import_review", None)
                ):
                    node.attrs = attrs
        if scope_type in ("node", "nodes") and ids:
            chosen = select(Node).where(Node.id.in_(ids)).order_by(Node.id).with_for_update()
            picked = list(await db.scalars(chosen))
            await mp.forget_unchosen(db, picked)
            for node in picked:
                if monitor_choice.is_manual(node.attrs):
                    attrs = dict(node.attrs or {})
                    attrs[monitor_choice.KEY] = (
                        monitor_choice.NAMED
                    )  # this policy, nothing inherited
                    attrs["named_policy_selection"] = True  # the policy, not «recommended»
                    node.attrs = attrs
        if scope_type == "nodes":
            for node_id in ids:
                bound = (
                    await mp.add_binding(db, policy.id, "node", str(node_id), by=actor(request))
                    or bound
                )
        elif scope_type in mp.SCOPE_TYPES:
            bound = await mp.add_binding(db, policy.id, scope_type, scope_value, by=actor(request))
    prev = await mp.apply_rules(db, rules, ids, user_id=info.user.id)
    await mp.record_authorization(
        db, actor(request), via="aplicar política", policy=policy,
        scope_type=scope_type, scope_value=scope_value, node_ids=ids,
        extra={"binding_saved": bound, "activated": prev.to_activate},
    )  # fmt: skip
    await audit_action(
        request,
        db,
        "monpolicy.apply",
        object_type="monitoring_policy",
        object_id=policy.id,
        summary=(
            f"Política «{policy.name}» aplicada a {SCOPE_LABELS.get(scope_type, scope_type)}"
            f" {scope_value}: {prev.to_activate} ítems activados en {prev.nodes} nodo(s)"
        ).replace("  ", " "),
        after={
            "scope_type": scope_type,
            "scope_value": scope_value,
            "nodes": prev.nodes,
            "activated": prev.to_activate,
            "already": prev.already,
            "binding_saved": bound,
        },
    )
    await db.commit()
    log.info(
        "monpolicy_applied",
        by=info.user.id,
        policy_id=policy.id,
        scope=scope_type,
        nodes=prev.nodes,
        activated=prev.to_activate,
        bound=bound,
    )
    back = str(form.get("back") or "/policies")
    if not back.startswith("/") or back.startswith("//"):
        back = "/policies"
    sep = "&" if "?" in back else "?"
    return RedirectResponse(f"{back}{sep}saved={prev.to_activate}", status_code=303)


@router.post("", dependencies=[CSRF])
async def create_policy(request: Request, db: DB, info: Manager) -> Response:
    form = await request.form()
    try:
        async with db.begin_nested():
            policy = await mp.create_policy(
                db,
                str(form.get("name") or ""),
                str(form.get("description") or ""),
                _rules_from_form(form),
                user_id=info.user.id,
                collection=_collection_from(form),
            )
    except mp.MonPolicyError as exc:
        if request.query_params.get("picker") == "1":
            return JSONResponse({"error": str(exc)}, status_code=400)
        return await _form_page(request, info, None, db, str(exc), 400)
    rules = await mp.rules_of(db, policy.id)
    await audit_action(
        request,
        db,
        "monpolicy.create",
        object_type="monitoring_policy",
        object_id=policy.id,
        summary=f"Política de monitoreo «{policy.name}» creada",
        after=_snap(policy, rules),
    )
    await db.commit()
    if request.query_params.get("picker") == "1":
        return JSONResponse({"id": policy.id, "label": policy.name})
    return RedirectResponse("/policies?saved=created", status_code=303)


@router.get("/{policy_id}/edit")
async def edit_policy(request: Request, db: DB, info: Manager, policy_id: int) -> Response:
    return await _form_page(request, info, await _policy(db, policy_id), db)


@router.post("/{policy_id}", dependencies=[CSRF])
async def update_policy(request: Request, db: DB, info: Manager, policy_id: int) -> Response:
    policy = await _policy(db, policy_id)
    before = _snap(policy, await mp.rules_of(db, policy.id))
    form = await request.form()
    try:
        raw_rules = _rules_from_form(form)
        collection = mp.validate_collection(_collection_from(form))
        if form.get("preview"):
            views = mp.validate_rules(raw_rules)
            nodes = await mp.bound_nodes(db, policy.id)
            return await _form_page(
                request,
                info,
                policy,
                db,
                rules={r.category: r for r in views},
                values={
                    "name": form.get("name"),
                    "description": form.get("description"),
                    "collection": collection,
                },
                before=policy.collection,
                impact=await mp.preview(db, views, [node.id for node in nodes]),
            )
        async with db.begin_nested():
            await mp.update_policy(
                db,
                policy,
                str(form.get("name") or ""),
                str(form.get("description") or ""),
                raw_rules,
                collection=collection if _collection_from(form) else None,
            )
    except mp.MonPolicyError as exc:
        if request.query_params.get("picker") == "1":
            return JSONResponse({"error": str(exc)}, status_code=400)
        return await _form_page(request, info, policy, db, str(exc), 400)
    after = _snap(policy, await mp.rules_of(db, policy.id))
    await audit_action(
        request,
        db,
        "monpolicy.update",
        object_type="monitoring_policy",
        object_id=policy.id,
        summary=f"Política de monitoreo «{policy.name}» editada",
        before=before,
        after=after,
    )
    await db.commit()
    if request.query_params.get("picker") == "1":
        return JSONResponse({"id": policy.id, "label": policy.name})
    return RedirectResponse("/policies?saved=updated", status_code=303)


@router.post("/{policy_id}/delete", dependencies=[CSRF])
async def delete_policy(request: Request, db: DB, info: Manager, policy_id: int) -> Response:
    policy = await _policy(db, policy_id)
    before = _snap(policy, await mp.rules_of(db, policy.id))
    await audit_action(
        request,
        db,
        "monpolicy.delete",
        object_type="monitoring_policy",
        object_id=policy.id,
        summary=f"Política de monitoreo «{policy.name}» eliminada",
        before=before,
    )
    await db.delete(policy)  # rules and bindings go with it; what was activated stays
    await db.commit()
    return RedirectResponse("/policies?saved=deleted", status_code=303)


@router.post("/{policy_id}/bindings/{binding_id}/delete", dependencies=[CSRF])
async def delete_binding(
    request: Request, db: DB, info: Manager, policy_id: int, binding_id: int
) -> Response:
    policy = await _policy(db, policy_id)
    binding = await db.get(MonitoringPolicyBinding, binding_id)
    if binding is None or binding.policy_id != policy.id:
        raise HTTPException(404, "Asociación no encontrada.")
    await audit_action(
        request,
        db,
        "monpolicy.unbind",
        object_type="monitoring_policy",
        object_id=policy.id,
        summary=(
            f"Política «{policy.name}»: asociación {binding.scope_type} "
            f"{binding.scope_value} quitada"
        ),
        before={"scope_type": binding.scope_type, "scope_value": binding.scope_value},
    )
    await db.delete(binding)
    await db.commit()
    return RedirectResponse("/policies?saved=unbound", status_code=303)
