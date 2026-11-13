"""Network graph in Cytoscape JSON, built from the LLDP neighbourhoods learned by CLI (ADR-033).

It is a graph of the NETWORK, not a map: no geography is drawn (``site.lat/lon`` travel in the node
data for a later milestone). Colours come from what zt-nms already stores (node reachability from
the status check and the state of the LLDP observations); the live readings of a link or node are
fetched on demand by the detail panels through the validator.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import LldpNeighbor, Node, Site, TopologyLink
from ztnms.modules.cli.parsers.lldp import canon_if
from ztnms.modules.topology import health

STATUSES = ("up", "down", "warning", "unmonitored")


@dataclass(slots=True)
class Filters:
    site: str = ""
    vendor: str = ""
    status: str = ""
    isolated: bool = False  # also draw nodes that have no LLDP neighbour
    hide_inferred: bool = False  # hide the links inferred from interface descriptions (ADR-041)


@dataclass(slots=True)
class _Edge:
    a: str
    b: str
    a_if: str
    b_if: str
    neighbour_ids: list[int] = field(default_factory=list)
    directions: set[str] = field(default_factory=set)  # which ends reported it
    active: bool = False
    last_seen: str = ""
    kind: str = "lldp"  # lldp | descriptor
    confidence: float = 1.0  # LLDP is certain by definition
    link_id: int = 0  # topology_link.id for inferred links
    evidence: str = ""


def _node_id(node_id: int) -> str:
    return f"n{node_id}"


def _ext_id(chassis: str) -> str:
    return "x" + chassis.replace(":", "")


def edge_state(a_status: str, b_status: str, *, active: bool, both_sides: bool, known: bool) -> str:
    """Colour class of a link from STORED data: down / warn / ok / unknown."""
    if "down" in (a_status, b_status):
        return "down"
    if not known or "unmonitored" in (a_status, b_status):
        return "unknown"
    if not active or not both_sides or "warning" in (a_status, b_status):
        return "warn"
    return "ok"


async def build_graph(
    db: AsyncSession, flt: Filters, limits: health.Limits | None = None
) -> dict[str, Any]:
    limits = limits or health.Limits()
    sites = {s.id: s for s in (await db.execute(select(Site))).scalars()}
    nodes = {n.id: n for n in (await db.execute(select(Node))).scalars()}
    rows = list(
        (
            await db.execute(
                select(LldpNeighbor).order_by(LldpNeighbor.node_id, LldpNeighbor.local_if)
            )
        ).scalars()
    )

    def in_scope(n: Node) -> bool:
        site = sites.get(n.site_id)
        return (
            (not flt.site or (site is not None and site.name.lower() == flt.site.lower()))
            and (not flt.vendor or (n.vendor or "").lower() == flt.vendor.lower())
            and (not flt.status or n.mon_status == flt.status)
        )

    scope = {i for i, n in nodes.items() if in_scope(n)}
    edges: dict[frozenset[tuple[str, str]], _Edge] = {}
    ghosts: dict[str, dict[str, Any]] = {}
    context: set[int] = set()
    for r in rows:
        if r.node_id not in nodes:
            continue
        remote_known = r.remote_node_id in nodes if r.remote_node_id else False
        if r.node_id not in scope and not (remote_known and r.remote_node_id in scope):
            continue
        a = _node_id(r.node_id)
        if remote_known and r.remote_node_id is not None:
            b = _node_id(r.remote_node_id)
            if r.node_id not in scope:
                context.add(r.node_id)
            if r.remote_node_id not in scope:
                context.add(r.remote_node_id)
        else:
            if flt.status or flt.vendor:
                continue  # an unknown neighbour has no status or vendor to match
            b = _ext_id(r.remote_chassis_id)
            ghosts.setdefault(
                b,
                {
                    "id": b,
                    "label": r.remote_sys_name or r.remote_chassis_id,
                    "chassis_id": r.remote_chassis_id,
                    "mgmt_ip": str(r.remote_mgmt_ip) if r.remote_mgmt_ip else None,
                    "status": "external",
                    "seen_by": [],
                },
            )["seen_by"].append(nodes[r.node_id].label)
        key = frozenset({(a, canon_if(r.local_if)), (b, canon_if(r.remote_if))})
        edge = edges.get(key)
        if edge is None:
            edge = edges[key] = _Edge(a, b, r.local_if, r.remote_if)
        edge.neighbour_ids.append(r.id)
        edge.directions.add(a)
        edge.active = edge.active or r.state == "active"
        edge.last_seen = max(edge.last_seen, r.last_seen_at.isoformat())

    lldp_pairs = {frozenset({e.a, e.b}) for e in edges.values()}
    pop_nodes: dict[str, dict[str, Any]] = {}
    if not flt.hide_inferred:
        for ln in (
            await db.execute(select(TopologyLink).order_by(TopologyLink.node_id, TopologyLink.id))
        ).scalars():
            n = nodes.get(ln.node_id)
            if n is None:
                continue
            remote_known = ln.remote_node_id in nodes if ln.remote_node_id else False
            if n.id not in scope and not (remote_known and ln.remote_node_id in scope):
                continue
            a = _node_id(ln.node_id)
            if remote_known and ln.remote_node_id is not None:
                b = _node_id(ln.remote_node_id)
                if ln.node_id not in scope:
                    context.add(ln.node_id)
                if ln.remote_node_id not in scope:
                    context.add(ln.remote_node_id)
            else:
                if flt.status or flt.vendor:
                    continue
                site = sites.get(ln.remote_site_id)
                b = f"p{ln.remote_site_id}"
                pop_nodes.setdefault(
                    b,
                    {
                        "id": b,
                        "label": (site.nemonico if site else ln.matched) or ln.matched,
                        "status": "pop",
                        "pop": ln.matched,
                        "seen_by": [],
                    },
                )["seen_by"].append(n.label)
            if frozenset({a, b}) in lldp_pairs:
                continue  # LLDP knows this adjacency: the inferred one adds nothing
            edges[frozenset({(a, f"d{ln.id}"), (b, "")})] = _Edge(
                a, b, ln.local_if, "", [ln.id], {a}, True, ln.last_seen_at.isoformat(),
                "descriptor", ln.confidence, ln.id, ln.evidence,
            )  # fmt: skip

    linked = {e.a for e in edges.values()} | {e.b for e in edges.values()}
    out_nodes: list[dict[str, Any]] = []
    status_of: dict[str, str] = {}
    for nid in sorted(scope | context):
        n = nodes[nid]
        gid = _node_id(nid)
        if gid not in linked and not flt.isolated:
            continue
        site = sites.get(n.site_id)
        status_of[gid] = n.mon_status
        out_nodes.append(
            {
                "data": {
                    "id": gid,
                    "node_id": n.id,
                    "label": n.label,
                    "mgmt_ip": str(n.mgmt_ip),
                    "vendor": n.vendor,
                    "model": n.model,
                    "site": site.name if site else None,
                    "status": n.mon_status,
                    "lat": site.lat if site else None,  # ready for the geographic view (later)
                    "lon": site.lon if site else None,
                },
                "classes": n.mon_status
                + (" context" if nid in context and nid not in scope else ""),
            }
        )
    # State of every LLDP link from its two ends (operStatus, Rx power): see health.py
    ends = await health.load_ends(
        db,
        {int(x[1:]) for e in edges.values() if e.kind == "lldp" for x in (e.a, e.b) if x[0] == "n"},
    )
    broken_ghosts: set[str] = set()
    link_health: dict[int, tuple[health.Health, str, str]] = {}
    for e in edges.values():
        if e.kind != "lldp" or e.a not in status_of or (e.b not in status_of and e.b not in ghosts):
            continue
        a_node = int(e.a[1:]) if e.a[0] == "n" else None
        b_node = int(e.b[1:]) if e.b[0] == "n" else None
        h = health.combine(
            [
                health.end_health(ends, a_node, e.a_if, limits),
                health.end_health(ends, b_node, e.b_if, limits),
            ]
        )
        link_health[min(e.neighbour_ids)] = (h, e.a, e.b)
        if h.level == "down" and e.b[0] == "x":
            broken_ghosts.add(e.b)  # a one-ended link whose local port is down or dark
    for gid, g in ghosts.items():
        status_of[gid] = "external"
        broken = gid in broken_ghosts
        out_nodes.append(
            {"data": {**g, "broken": broken}, "classes": "external" + (" broken" if broken else "")}
        )
    for gid, g in pop_nodes.items():
        if gid in linked:
            status_of[gid] = "pop"
            out_nodes.append({"data": g, "classes": "pop"})

    out_edges: list[dict[str, Any]] = []
    for e in edges.values():
        if e.a not in status_of or e.b not in status_of:
            continue
        if e.kind == "descriptor":
            out_edges.append(
                {
                    "data": {
                        "id": f"d{e.link_id}",
                        "link_id": e.link_id,
                        "neighbour_id": 0,
                        "kind": "descriptor",
                        "confidence": e.confidence,
                        "source": e.a,
                        "target": e.b,
                        "source_if": e.a_if,
                        "target_if": "",
                        "label": f"{e.a_if} ≈ {e.evidence[:30]}",
                        "state": "inferred",
                        "evidence": e.evidence,
                        "lldp_active": False,
                        "both_sides": False,
                        "last_seen": e.last_seen,
                    },
                    "classes": "inferred descriptor",
                }
            )
            continue
        both = len(e.directions) == 2
        state = edge_state(
            status_of[e.a],
            status_of[e.b],
            active=e.active,
            both_sides=both or e.b.startswith("x"),
            known=not e.b.startswith("x"),
        )
        h, _a, _b = link_health.get(min(e.neighbour_ids), (health.Health("na", ""), "", ""))
        node_down = "down" in (status_of[e.a], status_of[e.b])
        # priority: red (down / no light) > orange (degraded) > the old green / amber / grey
        if h.level == "down" or node_down:
            state = "down"
        elif h.level == "degraded":
            state = "degraded"
        status = {"down": "DOWN", "degraded": "DEGRADADO", "ok": "OK", "warn": "DUDOSO"}.get(
            state, "SIN DATOS"
        )
        if state == "ok" and h.level == "na":
            status = "OK"  # reachable nodes, LLDP seen from both ends, but no port data yet
        reason = h.reason or (
            "un nodo del enlace no responde por SNMP" if node_down and h.level != "down" else ""
        )
        headline = h.headline() if h.level in ("down", "degraded") else status
        tip = f"{headline} — {reason}" if reason else headline
        out_edges.append(
            {
                "data": {
                    "id": f"l{min(e.neighbour_ids)}",
                    "neighbour_id": min(e.neighbour_ids),
                    "source": e.a,
                    "target": e.b,
                    "source_if": e.a_if,
                    "target_if": e.b_if,
                    "label": f"{e.a_if} ↔ {e.b_if}",
                    "state": state,
                    "health": {**health.as_dict(h), "status": status, "headline": headline},
                    "tip": f"{e.a_if} ↔ {e.b_if}: {tip}",
                    "kind": "lldp",
                    "confidence": 1.0,
                    "lldp_active": e.active,
                    "both_sides": both,
                    "last_seen": e.last_seen,
                },
                "classes": state + ("" if e.active else " stale") + ("" if both else " oneway"),
            }
        )
    vendors = sorted({v for (v,) in await db.execute(select(Node.vendor).distinct()) if v})
    return {
        "elements": {"nodes": out_nodes, "edges": out_edges},
        "meta": {
            "nodes": len(out_nodes),
            "edges": len(out_edges),
            "layout": "cose",
            "filters": {
                "sites": sorted(s.name for s in sites.values()),
                "vendors": vendors,
                "statuses": list(STATUSES),
            },
            "counts": await _status_counts(db),
        },
    }


async def _status_counts(db: AsyncSession) -> dict[str, int]:
    rows = dict(
        (await db.execute(select(Node.mon_status, func.count()).group_by(Node.mon_status))).all()
    )
    return {s: int(rows.get(s, 0)) for s in STATUSES}
