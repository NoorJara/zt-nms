"""Catalog of a node (ARCHITECTURE 4.4-4.5): what THIS device has, by category with counts; the
operator activates recommended items, selects by item or category and sets intervals. Monitored
items are polled from M8; a deselected item keeps a disabled monitored item (so the automatic mode
never re-activates what the operator turned off)."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select

from ztnms.core import auth, batch_review, custom_items, monitor_choice, monpolicy
from ztnms.core import policy as pol
from ztnms.core.catalog import catalog_counts
from ztnms.core.fleet import fleet_keys
from ztnms.core.logging import get_logger
from ztnms.core.models import (
    AppUser,
    CatalogItem,
    MonitoredItem,
    MonitoringPolicy,
    MonitoringPolicyBinding,
    Node,
    NodeComponent,
    NodeStage,
)
from ztnms.core.roles import UserRole
from ztnms.i18n import translate_text as _t
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF_LARGE, DB, LARGE_FORM_FIELDS, get_state, require_permission
from ztnms.web.routes.data import Row, display_value

router = APIRouter(prefix="/inventory/nodes")
log = get_logger("ztnms.catalog")
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.view"))]
Manager = Annotated[auth.SessionInfo, Depends(require_permission("core.catalog.manage"))]

FILTERS = ("up", "traffic", "lldp", "physical", "sub", "values")
# Display order of the groups on the page (the user's M10 order); LLDP goes last.
ORDER = (
    "base",
    "interfaces",
    "mpls",
    "optics",
    "protocols",
    "environment",
    "alarms",
    "transport_radio",
    "lldp",
)
CUSTOM_LABEL = "Ítems por OID (definidos por el operador)"
INVENTORY_KINDS = ("entity",)
ALARM_KINDS = ("active_alarm",)


async def counts_by_category(db: DB, node_id: int) -> dict[str, dict[str, int]]:
    return await catalog_counts(db, node_id)


def _interface_ok(attrs: dict[str, Any], flt: set[str]) -> bool:
    if "up" in flt and not attrs.get("up"):
        return False
    if "traffic" in flt and not attrs.get("traffic"):
        return False
    if "lldp" in flt and not attrs.get("lldp_neighbor"):
        return False
    if "physical" in flt and not attrs.get("physical"):
        return False
    return not ("sub" in flt and "." not in str(attrs.get("_key", "")))


def _has_values(items: list[tuple[CatalogItem, MonitoredItem | None]]) -> bool:
    """An optic "with values": a reading at discovery or from the poller."""
    return any(
        i.attrs.get("value_at_discovery") is not None
        or (m is not None and m.last_value is not None)
        for i, m in items
    )


async def _components(db: DB, node_id: int, kinds: tuple[str, ...]) -> list[NodeComponent]:
    res = await db.execute(
        select(NodeComponent)
        .where(
            NodeComponent.node_id == node_id,
            NodeComponent.kind.in_(kinds),
            NodeComponent.valid_to.is_(None),
        )
        .order_by(NodeComponent.id)
    )
    return list(res.scalars())


async def _rows(
    db: DB, node_id: int, category: str, flt: set[str]
) -> list[tuple[str, dict[str, Any], list[tuple[CatalogItem, MonitoredItem | None]]]]:
    """Items of a category grouped by instance: (instance, component attrs, [(item, monitored)])."""
    res = await db.execute(
        select(CatalogItem, MonitoredItem, NodeComponent)
        .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .outerjoin(NodeComponent, NodeComponent.id == CatalogItem.component_id)
        .where(
            CatalogItem.node_id == node_id,
            CatalogItem.category == category,
            CatalogItem.gone_at.is_(None),
        )
        .order_by(CatalogItem.id)
    )
    groups: dict[str, list[tuple[CatalogItem, MonitoredItem | None]]] = defaultdict(list)
    attrs: dict[str, dict[str, Any]] = {}
    for item, mon, comp in res:
        groups[item.instance].append((item, mon))
        if comp is not None:
            attrs[item.instance] = {**(comp.attrs or {}), "_key": comp.key}
    out = []
    for instance, items in groups.items():
        a = attrs.get(instance, {})
        if category == pol.Category.INTERFACES.value and flt and not _interface_ok(a, flt):
            continue
        if category == pol.Category.OPTICS.value and "values" in flt and not _has_values(items):
            continue
        out.append((instance, a, items))
    return out


@router.get("/{node_id}/catalog")
async def node_catalog(
    request: Request, db: DB, info: Viewer, node_id: int, category: str = ""
) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    counts = await counts_by_category(db, node_id)
    fleet = await fleet_keys(db, node)
    by_value = {c.value: c for c in pol.Category}
    cats: list[Any] = [by_value[v] for v in ORDER if counts.get(v, {}).get("total")]
    if counts.get(custom_items.CATEGORY, {}).get("total"):
        # operator-defined OID items: not a discovery part, so not in the policy's Category enum
        cats.append(SimpleNamespace(value=custom_items.CATEGORY, label=CUSTOM_LABEL))
    flt = {f for f in FILTERS if request.query_params.get(f)}
    sections = [{"category": c, "rows": await _rows(db, node_id, c.value, flt)} for c in cats]
    inventory = await _components(db, node_id, INVENTORY_KINDS)
    alarms = await _components(db, node_id, ALARM_KINDS)
    policy = await pol.effective_policy(db, node, get_state(request).settings)
    summary = await _summary(db, node, cats, sections)
    proposals = await _proposals(db, node, policy)
    status = await _status(db, node_id)
    can_manage = UserRole(info.user.role).at_least(
        get_state(request).permissions["core.catalog.manage"]
    )
    return render(
        request,
        "inventory/catalog.html",
        info,
        node=node,
        counts=counts,
        categories=cats,
        sections=sections,
        opened=category,
        inventory=inventory,
        alarms=alarms,
        filters=flt,
        fleet=fleet,
        policy=policy,
        can_manage=can_manage,
        discovery=(node.attrs or {}).get("discovery") or {},
        summary=summary,
        proposals=proposals,
        mon_status=status,
        busy=await _busy(db, node_id),
        manual=monitor_choice.is_manual(node.attrs),
        state_of=monitor_choice.item_state,
        state_labels=monitor_choice.STATE_LABELS,
        instance_label=instance_label,
    )


def instance_label(instance: str, attrs: dict[str, Any]) -> str:
    """What an instance of the catalog is, in words, from what the discovery read about it."""
    if attrs.get("_table") == "bgp_peer":
        remote = f" · AS remoto {attrs['remote_as']}" if attrs.get("remote_as") else ""
        return f"Vecino BGP {instance}{remote}"
    return instance


async def _busy(db: DB, node_id: int) -> bool:
    found = await db.scalar(
        select(NodeStage.node_id)
        .where(
            NodeStage.node_id == node_id,
            NodeStage.stage.in_(("identify", "discover", "catalog")),
            NodeStage.status.in_(("pending", "running")),
        )
        .limit(1)
    )
    return found is not None


async def _summary(db: DB, node: Node, cats: list[Any], sections: list[Any]) -> dict[str, Any]:
    """The first thing to read after a discovery: which equipment, when, how complete, what was
    found, and (apart) what was not observed or could not be verified."""
    found = await batch_review.nodes(db, "", node_id=node.id)
    state = found[0].state if found else "pending"
    counted = []
    for sec in sections:
        items = sum(len(i) for _n, _a, i in sec["rows"])
        if items:
            counted.append((sec["category"], items, len(sec["rows"])))
    groups, _others = await batch_review.groups(db, found)
    labels = {c.value: c.label for c in pol.Category}
    gaps = [
        (labels.get(g.category, g.category), g.label, "absent" if g.absent else "pending")
        for g in groups
        if not g.found
    ]
    return {
        "state": state,
        "state_label": batch_review.STATE_LABELS[state],
        "detail": found[0].detail if found else "",
        "counted": counted,
        "total": sum(n for _c, n, _i in counted),
        "gaps": gaps,
    }


async def _proposals(db: DB, node: Node, policy: pol.EffectivePolicy) -> list[dict[str, Any]]:
    """For a node whose operator decides: what the inherited and bound policies WOULD turn on,
    named with where each one comes from. Nothing here activates anything."""
    if not monitor_choice.is_manual(node.attrs):
        return []
    out: list[dict[str, Any]] = []
    if policy.catalog_mode is pol.CatalogMode.AUTO:
        res = await db.scalars(
            select(CatalogItem.id)
            .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
            .where(
                CatalogItem.node_id == node.id,
                CatalogItem.recommended.is_(True),
                CatalogItem.gone_at.is_(None),
                MonitoredItem.id.is_(None),
            )
        )
        origin = {
            "builtin": _t("modo de catálogo de fábrica"),
            "global": _t("modo de catálogo global"),
            "site": _t("modo de catálogo del sitio"),
            "role": _t("modo de catálogo del rol"),
        }
        out.append(
            {
                "name": "Activar recomendados del perfil",
                "origin": origin.get(
                    policy.origin("catalog_mode") or "", _t("modo de catálogo del nodo")
                ),
                "items": len(list(res)),
            }
        )
    for pid in await monpolicy.bindings_for_node(db, node):
        named = await db.get(MonitoringPolicy, pid)
        if named is None:
            continue
        scopes = await db.scalars(
            select(MonitoringPolicyBinding.scope_type).where(
                MonitoringPolicyBinding.policy_id == pid
            )
        )
        prev = await monpolicy.preview(db, await monpolicy.rules_of(db, pid), [node.id])
        out.append(
            {
                "name": f"Política «{named.name}»",
                "origin": "asociada a " + ", ".join(sorted(set(scopes))),
                "items": prev.to_activate,
            }
        )
    return out


async def _status(db: DB, node_id: int) -> dict[str, Any]:
    """Every selected item with its state, value, time and how it was turned on."""
    res = await db.execute(
        select(CatalogItem, MonitoredItem, NodeComponent, AppUser.username)
        .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .outerjoin(NodeComponent, NodeComponent.id == CatalogItem.component_id)
        .outerjoin(AppUser, AppUser.id == MonitoredItem.created_by)
        .where(
            CatalogItem.node_id == node_id,
            CatalogItem.gone_at.is_(None),
            MonitoredItem.enabled.is_(True),
        )
        .order_by(CatalogItem.id)
    )
    rows = []
    for item, mon, comp, user in res:
        state = monitor_choice.item_state(mon)
        attrs = (comp.attrs or {}) if comp is not None else {}
        rows.append(
            {
                "item": item,
                "mon": mon,
                "state": state,
                "label": instance_label(item.instance, attrs),
                "value": display_value(Row(item=item, mon=mon))
                if state == monitor_choice.MEASURING
                else None,
                "origin": monitor_choice.activation_origin(mon),
                "user": user,
            }
        )
    total = await db.scalar(
        select(func.count(CatalogItem.id)).where(
            CatalogItem.node_id == node_id, CatalogItem.gone_at.is_(None)
        )
    )
    return {
        "rows": rows,
        "unselected": int(total or 0) - len(rows),
        "waiting": sum(r["state"] == monitor_choice.WAITING for r in rows),
        "measuring": sum(r["state"] == monitor_choice.MEASURING for r in rows),
        "errors": sum(r["state"] == monitor_choice.ERROR for r in rows),
    }


@router.get("/{node_id}/monitoring-status")
async def monitoring_status(request: Request, db: DB, info: Viewer, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    return render(
        request,
        "inventory/_monitoring_status.html",
        info,
        node=node,
        mon_status=await _status(db, node_id),
        state_labels=monitor_choice.STATE_LABELS,
    )


@router.get("/{node_id}/catalog-progress")
async def catalog_progress(db: DB, info: Viewer, node_id: int) -> Response:
    """Polled while the discovery runs: asks the browser to reload once it finished."""
    if await _busy(db, node_id):
        return Response(status_code=204)
    return Response(status_code=200, headers={"HX-Refresh": "true"})


def _ids(form: Any, name: str) -> set[int]:
    return {int(str(v)) for v in form.getlist(name) if str(v).isdigit()}


def _interval(raw: Any) -> int | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if not text.isdigit() or not 30 <= int(text) <= 86400:
        raise HTTPException(400, "Intervalo inválido (30 a 86400 s).")
    return int(text)


async def _node_items(db: DB, node_id: int, ids: set[int]) -> list[Any]:
    res = await db.execute(
        select(CatalogItem, MonitoredItem, NodeComponent)
        .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .outerjoin(NodeComponent, NodeComponent.id == CatalogItem.component_id)
        .where(
            CatalogItem.node_id == node_id,
            CatalogItem.gone_at.is_(None),
            CatalogItem.id.in_(ids),
        )
        .order_by(CatalogItem.id)
    )
    return list(res.all())


@router.post("/{node_id}/selection/review", dependencies=[CSRF_LARGE])
async def review_selection(request: Request, db: DB, info: Manager, node_id: int) -> Response:
    """Step 2: what confirming would do (nothing is written here)."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = await request.form(max_fields=LARGE_FORM_FIELDS)
    shown, checked = _ids(form, "shown"), _ids(form, "item")
    plan: dict[str, list[dict[str, Any]]] = {"start": [], "stop": [], "retime": [], "keep": []}
    for item, mon, comp in await _node_items(db, node_id, shown):
        interval = _interval(form.get(f"interval_{item.id}"))
        active = bool(mon and mon.enabled)
        row = {
            "item": item,
            "label": instance_label(item.instance, (comp.attrs or {}) if comp else {}),
            "interval": interval or (mon.interval_s if mon else item.suggested_interval_s),
        }
        if item.id in checked and not active:
            plan["start"].append(row)
        elif item.id not in checked and active:
            plan["stop"].append(row)
        elif active and interval and mon.interval_s != interval:
            plan["retime"].append(row)
        elif active:
            plan["keep"].append(row)
    total = await db.scalar(
        select(func.count(CatalogItem.id)).where(
            CatalogItem.node_id == node_id, CatalogItem.gone_at.is_(None)
        )
    )
    return render(
        request,
        "inventory/catalog_confirm.html",
        info,
        node=node,
        plan=plan,
        found=int(total or 0),
        chosen=len(plan["start"]) + len(plan["retime"]) + len(plan["keep"]),
    )


@router.post("/{node_id}/selection/apply", dependencies=[CSRF_LARGE])
async def apply_selection(request: Request, db: DB, info: Manager, node_id: int) -> Response:
    """Step 3: write exactly what was confirmed. Repeating the same post changes nothing more."""
    node = await db.get(Node, node_id, with_for_update=True)  # one confirmation at a time
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = await request.form(max_fields=LARGE_FORM_FIELDS)
    start, stop, retime = _ids(form, "start"), _ids(form, "stop"), _ids(form, "retime")
    started = stopped = changed = 0
    for item, mon, _comp in await _node_items(db, node_id, start | stop | retime):
        interval = _interval(form.get(f"interval_{item.id}"))
        if item.id in start:
            if mon is None:
                db.add(
                    MonitoredItem(
                        catalog_item_id=item.id,
                        interval_s=interval or item.suggested_interval_s,
                        enabled=True,
                        origin="manual",
                        created_by=info.user.id,
                    )
                )
                started += 1
            elif not mon.enabled:
                mon.enabled = True
                mon.created_at = datetime.now(UTC)
                mon.created_by, mon.origin = info.user.id, "manual"
                mon.interval_s = interval or mon.interval_s
                started += 1
        elif item.id in stop and mon is not None and mon.enabled:
            mon.enabled = False
            stopped += 1
        elif item.id in retime and mon is not None and interval and mon.interval_s != interval:
            mon.interval_s = interval
            changed += 1
    await audit_action(
        request,
        db,
        "catalog.update",
        object_type="node",
        object_id=node_id,
        summary=f"Nodo {node.label}: selección confirmada: {started} activados, "
        f"{stopped} detenidos, {changed} intervalos cambiados",
        after={"activated": started, "deactivated": stopped, "interval_changed": changed},
    )
    await db.commit()
    return RedirectResponse(
        f"/inventory/nodes/{node_id}/catalog?applied={started}-{stopped}-{changed}#monitoreo",
        status_code=303,
    )


@router.post("/{node_id}/catalog/{category}", dependencies=[CSRF_LARGE])
async def save_catalog(
    request: Request, db: DB, info: Manager, node_id: int, category: str
) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    if category not in {c.value for c in pol.Category} | {custom_items.CATEGORY}:
        raise HTTPException(404, "Categoría desconocida.")
    form = await request.form()
    action = str(form.get("action") or "save")
    fleet = await fleet_keys(db, node) if action == "fleet" else set()
    shown = {int(str(v)) for v in form.getlist("shown") if str(v).isdigit()}
    checked = {int(str(v)) for v in form.getlist("item") if str(v).isdigit()}
    cat_interval_raw = str(form.get("category_interval") or "").strip()
    try:
        cat_interval = int(cat_interval_raw) if cat_interval_raw else None
        if cat_interval is not None and not 30 <= cat_interval <= 86400:
            raise ValueError
    except ValueError:
        raise HTTPException(400, "Intervalo inválido (30 a 86400 s).") from None
    res = await db.execute(
        select(CatalogItem, MonitoredItem)
        .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .where(
            CatalogItem.node_id == node_id,
            CatalogItem.category == category,
            CatalogItem.gone_at.is_(None),
            CatalogItem.id.in_(shown),
        )
    )
    activated = deactivated = changed = 0
    for item, mon in res:
        if action == "recommended":
            want = item.recommended or bool(mon and mon.enabled)
        elif action == "fleet":  # what the profile recommends plus what the similar nodes monitor
            want = item.recommended or item.metric_key in fleet or bool(mon and mon.enabled)
        elif action == "all":
            want = True
        elif action == "none":
            want = False
        else:
            want = item.id in checked
        per_item = str(form.get(f"interval_{item.id}") or "").strip()
        interval = int(per_item) if per_item.isdigit() else None
        if interval is not None and not 30 <= interval <= 86400:
            interval = None
        interval = interval or cat_interval
        if want:
            if mon is None:
                db.add(
                    MonitoredItem(
                        catalog_item_id=item.id,
                        interval_s=interval or item.suggested_interval_s,
                        enabled=True,
                        origin="manual",
                        created_by=info.user.id,
                    )
                )
                activated += 1
            else:
                if not mon.enabled:
                    mon.enabled = True
                    mon.created_at = datetime.now(UTC)  # a new activation: wait for a new sample
                    activated += 1
                if interval and mon.interval_s != interval:
                    mon.interval_s = interval
                    changed += 1
        elif mon is not None and mon.enabled:
            mon.enabled = False
            deactivated += 1
    await audit_action(
        request,
        db,
        "catalog.update",
        object_type="node",
        object_id=node_id,
        summary=(
            f"Catálogo de {node.label} ({category}): {activated} activados, "
            f"{deactivated} desactivados, {changed} intervalos cambiados"
        ),
        after={
            "category": category,
            "action": action,
            "activated": activated,
            "deactivated": deactivated,
            "interval_changed": changed,
            "category_interval": cat_interval,
        },
    )
    await db.commit()
    log.info(
        "catalog_updated",
        by=info.user.id,
        node_id=node_id,
        category=category,
        activated=activated,
        deactivated=deactivated,
    )
    back = str(form.get("back") or f"/inventory/nodes/{node_id}/catalog?category={category}")
    if not back.startswith(f"/inventory/nodes/{node_id}/catalog"):
        back = f"/inventory/nodes/{node_id}/catalog?category={category}"
    sep = "&" if "?" in back else "?"
    return RedirectResponse(f"{back}{sep}saved={activated}-{deactivated}", status_code=303)
