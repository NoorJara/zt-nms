"""Pages and API of the ``topology`` module: the network graph (M5b) and the LLDP neighbour list.

LLDP is learned ONLY by CLI (ADR-033). The graph is a graph of the network, not a map."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import exists, select
from sqlalchemy.orm import aliased

from ztnms.core import auth, impact, pipeline
from ztnms.core.crypto import CryptoError
from ztnms.core.models import (
    CatalogItem,
    LldpNeighbor,
    MonitoredItem,
    Node,
    NodeComponent,
    Site,
    TopologyLink,
)
from ztnms.core.roles import UserRole
from ztnms.modules.cli.access import CliNotConfiguredError, access_endpoint
from ztnms.modules.cli.parsers.lldp import canon_if
from ztnms.modules.topology import graph as graph_mod
from ztnms.modules.topology import health as health_mod
from ztnms.modules.topology import lldp
from ztnms.modules.topology.classification import classify
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Reader = Annotated[auth.SessionInfo, Depends(require_permission("topology.view"))]
Refresher = Annotated[auth.SessionInfo, Depends(require_permission("topology.refresh"))]

pages = APIRouter()
api = APIRouter()


def _limits(request: Request) -> health_mod.Limits:
    settings = get_state(request).settings
    return health_mod.Limits(settings.topology_rx_warn_dbm, settings.topology_rx_dead_dbm)


def _filters(
    site: str,
    vendor: str,
    status: str,
    isolated: str,
    hide_inferred: str = "",
    hide_transport: str = "",
) -> graph_mod.Filters:
    return graph_mod.Filters(
        hide_inferred=hide_inferred in ("1", "true", "on"),
        hide_transport=hide_transport in ("1", "true", "on"),
        site=site.strip(),
        vendor=vendor.strip(),
        status=status if status in graph_mod.STATUSES else "",
        isolated=isolated in ("1", "true", "on"),
    )


@api.get("/graph")
async def graph_api(
    request: Request,
    db: DB,
    _info: Reader,
    site: str = "",
    vendor: str = "",
    status: str = "",
    isolated: str = "",
    hide_inferred: str = "",
    hide_transport: str = "",
    view: str = "",
) -> dict[str, Any]:
    """Cytoscape JSON of the network graph: LLDP links (kind ``lldp``, confidence 1) and links
    inferred from interface descriptions (kind ``descriptor``, or ``transport`` when the local
    interface is a radio port; confidence below 1). ``hide_transport`` drops the transport layer."""
    return await graph_mod.build_graph(
        db,
        _filters(site, vendor, status, isolated, hide_inferred, hide_transport),
        _limits(request),
        map_view=view == "map",
    )


@pages.get("/")
async def graph_page(request: Request, db: DB, info: Reader) -> Response:
    state = get_state(request)
    can_add = state.modules.get("discovery") is not None and UserRole(info.user.role).at_least(
        state.permissions["core.inventory.edit"]
    )
    return render(request, "topology/graph.html", info, can_add=can_add)


# --- detail panels (HTMX fragments; the live readings reuse the validator) --------------------


def _validators_active(request: Request) -> bool:
    return get_state(request).modules.get("validators") is not None


def node_connections(rows: list[dict[str, Any]], node_id: int) -> list[dict[str, Any]]:
    """Orient each port pair to this node while retaining the original observations."""
    groups: dict[tuple[object, int], dict[str, Any]] = {}
    for row in rows:
        outbound = row["node_id"] == node_id
        if outbound:
            peer_id = row["remote_node_id"]
            peer = row["remote_node"] or row["remote_sys_name"] or row["chassis_id"]
            local, remote = row["local_if"], row["remote_if"]
        else:
            peer_id = row["node_id"]
            peer = row["node"]
            local, remote = row["remote_if"], row["local_if"]
        endpoint = f"n{peer_id}" if peer_id is not None else f"x{row['chassis_id']}"
        pair = graph_mod.port_pair(f"n{node_id}", local, endpoint, remote)
        suffix = 0 if canon_if(local) and canon_if(remote) else row["id"]
        group = groups.setdefault(
            (pair, suffix),
            {
                "peer": peer,
                "local": local,
                "remote": remote,
                "outbound": False,
                "inbound": False,
                "observations": [],
            },
        )
        group["outbound" if outbound else "inbound"] = True
        group["observations"].append(row)
    return list(groups.values())


@pages.get("/panel/node/{node_id}")
async def node_panel(request: Request, db: DB, info: Reader, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    site = await db.get(Site, node.site_id)
    rows = await neighbours(db, node_id=node_id, state="active")
    current_catalog = select(CatalogItem.id).where(
        CatalogItem.node_id == node_id, CatalogItem.gone_at.is_(None)
    )
    has_catalog, has_interfaces, has_samples = (
        await db.execute(
            select(
                current_catalog.exists(),
                exists().where(
                    NodeComponent.node_id == node_id,
                    NodeComponent.kind == "interface",
                    NodeComponent.valid_to.is_(None),
                ),
                current_catalog.join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
                .where(MonitoredItem.enabled.is_(True), MonitoredItem.last_at.is_not(None))
                .exists(),
            )
        )
    ).one()
    return render(
        request,
        "topology/_panel_node.html",
        info,
        node=node,
        classification=classify(node, site),
        connections=node_connections(rows, node_id),
        observation_count=len(rows),
        can_refresh=_can_refresh(request, info),
        validators=_validators_active(request),
        has_catalog=has_catalog,
        has_interfaces=has_interfaces,
        has_samples=has_samples,
    )


@pages.get("/impact/{node_id}")
async def impact_page(request: Request, db: DB, info: Reader, node_id: int) -> Response:
    """What loses connectivity if this node goes down, from the active LLDP links (read-only)."""
    node = await db.get(Node, node_id)
    if node is None or node.origin == "internal":
        raise HTTPException(404, "Nodo no encontrado.")
    adj, pe, all_nodes, nodes = await impact.load(db)
    res = impact.analyze(adj, node_id, pe, all_nodes=all_nodes)
    isolated = [nodes[i] for i in res.isolated]
    return render(
        request,
        "topology/impact.html",
        info,
        node=node,
        res=res,
        isolated=isolated,
        degraded=[nodes[i] for i in res.degraded],
        anchors=[nodes[i] for i in res.anchors],
        pops=await impact.pops_of(db, isolated, node),
        total=len(all_nodes),
    )


@api.get("/impact/{node_id}")
async def impact_api(db: DB, _info: Reader, node_id: int) -> dict[str, Any]:
    """The same result as JSON."""
    node = await db.get(Node, node_id)
    if node is None or node.origin == "internal":
        raise HTTPException(404, "Nodo no encontrado.")
    adj, pe, all_nodes, nodes = await impact.load(db)
    res = impact.analyze(adj, node_id, pe, all_nodes=all_nodes)

    def brief(ids: list[int]) -> list[dict[str, Any]]:
        return [
            {
                "id": i,
                "ip": str(nodes[i].mgmt_ip),
                "name": nodes[i].label,
                "site_id": nodes[i].site_id,
            }
            for i in ids
        ]

    return {
        "node_id": node_id,
        "basis": "active LLDP links between known nodes",
        "anchor_kind": res.anchor_kind,
        "anchors": brief(res.anchors),
        "isolated": brief(res.isolated),
        "degraded": brief(res.degraded),
        "no_path_before": res.no_path_before,
        "unlinked": res.unlinked,
    }


@pages.get("/panel/descriptor/{link_id}")
async def descriptor_panel(request: Request, db: DB, info: Reader, link_id: int) -> Response:
    link = await db.get(TopologyLink, link_id)
    if link is None:
        raise HTTPException(404, "Enlace no encontrado.")
    node = await db.get(Node, link.node_id)
    site = await db.get(Site, link.remote_site_id)
    remote = await db.get(Node, link.remote_node_id) if link.remote_node_id else None
    return render(
        request,
        "topology/_panel_descriptor.html",
        info,
        link=link,
        node=node,
        site=site,
        remote=remote,
    )


@pages.get("/panel/link/{neighbour_id}")
async def link_panel(request: Request, db: DB, info: Reader, neighbour_id: int) -> Response:
    row = await db.get(LldpNeighbor, neighbour_id)
    if row is None:
        raise HTTPException(404, "Enlace no encontrado.")
    node = await db.get(Node, row.node_id)
    remote = await db.get(Node, row.remote_node_id) if row.remote_node_id else None
    # the SAME verdict as the graph colours it with: state, word and why
    verdict = await graph_mod.neighbour_verdict(db, row, _limits(request))
    return render(
        request,
        "topology/_panel_link.html",
        info,
        row=row,
        node=node,
        remote=remote,
        verdict=verdict,
        can_check_alternative=_can_check_alternative(row),
        can_refresh=_can_refresh(request, info),
        validators=_validators_active(request),
    )


def _can_refresh(request: Request, info: auth.SessionInfo) -> bool:
    role = get_state(request).permissions.get("topology.refresh")
    return role is not None and UserRole(info.user.role).at_least(role)


async def _live_lldp(
    request: Request, db: DB, node: Node | None, row: LldpNeighbor | None, *, reverse: bool = False
) -> dict[str, Any]:
    view: dict[str, Any] = {
        "node": node.label if node else "Vecino fuera de inventario",
        "at": datetime.now(UTC),
        "source": "CLI",
        "status": "Sin acceso configurado",
    }
    if node is None:
        return view
    direction = (row.remote_if, row.local_if) if row and reverse else None
    try:
        method, port, _, _ = await access_endpoint(
            db, await db.get(Site, node.site_id), node.cli_method, node.cli_port
        )
        if port is not None and method is not None:
            view["source"] = f"{method.upper()} · puerto {port}"
        state = get_state(request)
        summary = await lldp.collect_node(state.session_factory, state.settings, node.id)
    except (lldp.LldpSkipError, CliNotConfiguredError) as exc:
        view["status"] = "Consulta no ejecutada"
        view["note"] = str(exc)
    except (RuntimeError, CryptoError) as exc:
        view["status"] = "Falló la consulta"
        view["note"] = str(exc)
    else:
        view.update(status="Consulta completada", at=summary.observed_at, summary=summary)
        if row is not None:
            if reverse and direction is not None:
                candidate_ports = tuple(canon_if(port) for port in direction)
                if not all(candidate_ports):
                    view["observation"] = "Puertos insuficientes para confirmar el enlace"
                    return view
                matched = any(
                    peer_id == row.node_id
                    and (canon_if(rec.local_if), canon_if(rec.remote_if)) == candidate_ports
                    for rec, peer_id in summary.observations
                )
            else:
                matched = any(
                    (rec.local_if, rec.chassis_id, rec.port_id)
                    == (row.local_if, row.remote_chassis_id, row.remote_port_id)
                    for rec, _peer_id in summary.observations
                )
            view["observation"] = "Enlace observado" if matched else "Enlace no observado"
    return view


async def _lldp_response(
    request: Request,
    db: DB,
    info: auth.SessionInfo,
    ends: list[dict[str, Any]],
    *,
    object_type: str,
    object_id: int,
) -> Response:
    await audit_action(
        request,
        db,
        "topology.refresh",
        object_type=object_type,
        object_id=object_id,
        summary="Actualización LLDP en vivo",
        after={"ends": [{k: end[k] for k in ("node", "source", "status")} for end in ends]},
    )
    await db.commit()
    response = render(request, "topology/_live_lldp.html", info, ends=ends)
    if any(end.get("summary") for end in ends):
        response.headers["HX-Trigger"] = "topology-graph-changed"
    return response


@pages.post("/panel/node/{node_id}/lldp", dependencies=[CSRF])
async def node_live_lldp(request: Request, db: DB, info: Refresher, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None or node.origin == "internal":
        raise HTTPException(404, "Nodo no encontrado.")
    result = await _live_lldp(request, db, node, None)
    return await _lldp_response(request, db, info, [result], object_type="node", object_id=node_id)


@pages.post("/panel/link/{neighbour_id}/lldp", dependencies=[CSRF])
async def link_live_lldp(request: Request, db: DB, info: Refresher, neighbour_id: int) -> Response:
    row = await db.get(LldpNeighbor, neighbour_id)
    if row is None:
        raise HTTPException(404, "Enlace no encontrado.")
    node = await db.get(Node, row.node_id)
    remote = await db.get(Node, row.remote_node_id) if row.remote_node_id else None
    local = await _live_lldp(request, db, node, row)
    other = await _live_lldp(request, db, remote, row, reverse=True)
    return await _lldp_response(
        request, db, info, [local, other], object_type="lldp_neighbor", object_id=neighbour_id
    )


@pages.post("/panel/link/{neighbour_id}/ports", dependencies=[CSRF])
async def link_live_ports(request: Request, db: DB, info: Reader, neighbour_id: int) -> Response:
    row = await db.get(LldpNeighbor, neighbour_id)
    if row is None or not _validators_active(request):
        raise HTTPException(404, "Lectura SNMP no disponible.")
    node = await db.get(Node, row.node_id)
    live: dict[str, Any] | None = None
    if node is not None:
        from ztnms.modules.validators import service

        result = await service.validate_nodes(
            db, get_state(request).settings, [node], link_ids={neighbour_id}, include_stale=True
        )
        links = result["nodes"][0]["links"]
        live = links[0] if links else None
    return render(request, "topology/_live_ports.html", info, live=live, at=datetime.now(UTC))


@pages.post("/panel/node/{node_id}/ports", dependencies=[CSRF])
async def node_live_ports(request: Request, db: DB, info: Reader, node_id: int) -> Response:
    if not _validators_active(request) or await db.get(Node, node_id) is None:
        raise HTTPException(404, "Lectura SNMP no disponible.")
    from ztnms.modules.validators import service

    report = await service.validate_node(db, get_state(request).settings, node_id)
    return render(
        request,
        "topology/_live_node_snmp.html",
        info,
        live=report["nodes"][0],
        at=datetime.now(UTC),
    )


def _can_check_alternative(row: LldpNeighbor) -> bool:
    return (
        row.remote_node_id is not None
        and row.remote_node_id != row.node_id
        and bool(canon_if(row.local_if))
        and bool(canon_if(row.remote_if))
    )


@pages.get("/panel/link/{neighbour_id}/alternative")
async def link_alternative(request: Request, db: DB, info: Reader, neighbour_id: int) -> Response:
    row = await db.get(LldpNeighbor, neighbour_id)
    if row is None:
        raise HTTPException(404, "Enlace no encontrado.")
    available = _can_check_alternative(row)
    path: list[graph_mod.ObservedHop] = []
    labels: dict[int, str] = {}
    if available:
        active = await db.scalars(
            select(LldpNeighbor)
            .where(LldpNeighbor.state == "active", LldpNeighbor.remote_node_id.is_not(None))
            .order_by(LldpNeighbor.id)
        )
        path = graph_mod.alternate_path(list(active), row)
        ids = {node_id for hop in path for node_id in (hop.source, hop.target)}
        if ids:
            nodes = await db.scalars(select(Node).where(Node.id.in_(ids)))
            labels = {node.id: node.label for node in nodes}
    return render(
        request,
        "topology/_link_alternative.html",
        info,
        available=available,
        path=path,
        labels=labels,
    )


# --- neighbour list -----------------------------------------------------------------------------


async def neighbours(
    db: DB, *, node_id: int | None = None, site: str | None = None, state: str | None = None
) -> list[dict[str, Any]]:
    local, remote = aliased(Node), aliased(Node)
    stmt = (
        select(LldpNeighbor, local, remote, Site.name)
        .join(local, local.id == LldpNeighbor.node_id)
        .join(Site, Site.id == local.site_id)
        .outerjoin(remote, remote.id == LldpNeighbor.remote_node_id)
        .order_by(Site.name, local.sys_name, LldpNeighbor.local_if)
    )
    if node_id is not None:
        stmt = stmt.where(
            (LldpNeighbor.node_id == node_id) | (LldpNeighbor.remote_node_id == node_id)
        )
    if site:
        stmt = stmt.where(Site.name == site)
    if state:
        stmt = stmt.where(LldpNeighbor.state == state)
    out = []
    for n, lnode, rnode, site_name in (await db.execute(stmt)).all():
        out.append(
            {
                "id": n.id,
                "site": site_name,
                "node_id": lnode.id,
                "node": lnode.label,
                "local_if": n.local_if,
                "remote_node_id": rnode.id if rnode else None,
                "remote_node": (rnode.label) if rnode else None,
                "remote_sys_name": n.remote_sys_name,
                "remote_if": n.remote_if,
                "remote_port_desc": n.remote_port_desc,
                "chassis_id": n.remote_chassis_id,
                "remote_mgmt_ip": str(n.remote_mgmt_ip) if n.remote_mgmt_ip else None,
                "state": n.state,
                "last_seen_at": n.last_seen_at.isoformat(),
            }
        )
    return out


@pages.get("/neighbours")
async def list_page(
    request: Request,
    db: DB,
    info: Reader,
    site: str | None = None,
    state: str | None = None,
    node_id: int | None = None,
) -> Response:
    rows = await neighbours(db, node_id=node_id, site=site or None, state=state or None)
    sites = [s for (s,) in (await db.execute(select(Site.name).order_by(Site.name))).all()]
    return render(
        request,
        "topology/neighbours.html",
        info,
        rows=rows,
        sites=sites,
        site=site or "",
        state=state or "",
        node_id=node_id,
    )


@pages.post("/nodes/{node_id}/refresh", dependencies=[CSRF])
async def refresh(request: Request, db: DB, info: Refresher, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    queued = await pipeline.enqueue(
        db, node.id, get_state(request).modules.pipeline_stages, only=["lldp"]
    )
    await audit_action(
        request,
        db,
        "topology.refresh",
        object_type="node",
        object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: refresco LLDP en cola ({', '.join(queued)})",
    )
    await db.commit()
    return RedirectResponse(f"/m/topology/neighbours?node_id={node.id}&queued=1", status_code=303)


@api.get("/lldp")
async def lldp_api(
    db: DB,
    _info: Reader,
    site: str | None = None,
    node_id: int | None = None,
    state: str | None = None,
) -> dict[str, Any]:
    return {"neighbours": await neighbours(db, node_id=node_id, site=site, state=state)}
