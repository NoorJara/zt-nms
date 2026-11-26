"""Catalog of a node (ARCHITECTURE 4.4-4.5): what THIS device has, by category with counts; the
operator activates recommended items, selects by item or category and sets intervals. Monitored
items are polled from M8; a deselected item keeps a disabled monitored item (so the automatic mode
never re-activates what the operator turned off)."""

from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from ztnms.core import auth, custom_items
from ztnms.core import policy as pol
from ztnms.core.catalog import catalog_counts
from ztnms.core.fleet import fleet_keys
from ztnms.core.logging import get_logger
from ztnms.core.models import CatalogItem, MonitoredItem, Node, NodeComponent
from ztnms.core.roles import UserRole
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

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
    )


@router.post("/{node_id}/catalog/{category}", dependencies=[CSRF])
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
