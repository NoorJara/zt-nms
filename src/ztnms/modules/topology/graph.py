"""Network graph in Cytoscape JSON, built from the LLDP neighbourhoods learned by CLI (ADR-033).

It is a graph of the NETWORK, not a map: no geography is drawn (``site.lat/lon`` travel in the node
data for a later milestone). Colours come from what zt-nms already stores (node reachability from
the status check and the state of the LLDP observations); the live readings of a link or node are
fetched on demand by the detail panels through the validator.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import monpolicy, policy, weekly
from ztnms.core.models import (
    Alert,
    CatalogItem,
    LldpNeighbor,
    MonitoredItem,
    Node,
    Policy,
    Site,
    TopologyLink,
)
from ztnms.modules.cli.parsers.lldp import canon_if
from ztnms.modules.topology import health
from ztnms.modules.topology.classification import classify

STATUSES = ("up", "down", "warning", "unmonitored")


@dataclass(slots=True)
class Filters:
    site: str = ""
    vendor: str = ""
    status: str = ""
    isolated: bool = False  # also draw nodes that have no LLDP neighbour
    hide_inferred: bool = False  # hide the links inferred from interface descriptions (ADR-041)
    hide_transport: bool = False  # hide the transport layer (radio links, M11 / ADR-044)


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
    kind: str = "lldp"  # lldp | descriptor | transport
    confidence: float = 1.0  # LLDP is certain by definition
    link_id: int = 0  # topology_link.id for inferred links
    evidence: str = ""


def port_pair[T](a: T, a_port: str, b: T, b_port: str) -> frozenset[tuple[T, str]]:
    return frozenset({(a, canon_if(a_port)), (b, canon_if(b_port))})


@dataclass(frozen=True, slots=True)
class ObservedHop:
    source: int
    source_port: str
    target: int
    target_port: str
    reciprocal: bool


def alternate_path(rows: list[LldpNeighbor], selected: LldpNeighbor) -> list[ObservedHop]:
    """Shortest LLDP path after removing observations using either selected port."""
    target = selected.remote_node_id
    if target is None:
        return []
    source = selected.node_id
    removed = port_pair(source, selected.local_if, target, selected.remote_if)
    adj: dict[int, dict[int, LldpNeighbor]] = {}
    directions: dict[frozenset[tuple[int, str]], set[int]] = {}
    for row in rows:
        a, b = row.node_id, row.remote_node_id
        if b is None or a == b or row.state != "active":
            continue
        if not canon_if(row.local_if) or not canon_if(row.remote_if):
            continue
        pair = port_pair(a, row.local_if, b, row.remote_if)
        if not pair.isdisjoint(removed):
            continue
        directions.setdefault(pair, set()).add(a)
        adj.setdefault(a, {}).setdefault(b, row)
        adj.setdefault(b, {}).setdefault(a, row)

    queue = deque([source])
    previous: dict[int, ObservedHop | None] = {source: None}
    while queue and target not in previous:
        a = queue.popleft()
        for b, row in sorted(adj.get(a, {}).items()):
            if b in previous:
                continue
            local, remote = row.local_if, row.remote_if
            if row.node_id != a:
                local, remote = remote, local
            pair = port_pair(a, local, b, remote)
            previous[b] = ObservedHop(a, local, b, remote, len(directions[pair]) == 2)
            queue.append(b)

    path: list[ObservedHop] = []
    hop = previous.get(target)
    while hop is not None:
        path.append(hop)
        hop = previous[hop.source]
    return path[::-1]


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


@dataclass(frozen=True, slots=True)
class Verdict:
    """What a link is: colour class, the word the UI shows and WHY (for tooltips and the panel)."""

    state: str  # ok | degraded | down | warn | unknown
    status: str  # OK | DEGRADADO | DOWN | DUDOSO | SIN DATOS
    headline: str  # "DEGRADADO (Rx -28.0 dBm)" for degraded, else the status
    reason: str


STATUS_WORD = {
    "ok": "OK",
    "degraded": "DEGRADADO",
    "down": "DOWN",
    "warn": "DUDOSO",
    "unknown": "SIN DATOS",
}


def _node_note(node: Node | None, what: str) -> str:
    if node is None:
        return ""
    detail = f" ({node.mon_detail})" if node.mon_detail else ""
    return f"nodo {node.label} {what}{detail}"


def judge(
    a: Node | None,
    b: Node | None,
    a_end: health.Health,
    b_end: health.Health,
    *,
    active: bool,
    both_sides: bool,
) -> Verdict:
    """Colour and reason of an LLDP link. ``b`` is None when the neighbour is not in zt-nms.

    Priority: red (an end is down / has no light, or a node does not answer) > orange (degraded
    power) > amber (doubtful) > green > grey. A node in WARNING for a reason that is not the link's
    (a recent reboot, a failed stage) does NOT make a link amber when BOTH ends have real port data
    and it is healthy: the link is judged by its own ports. WARNING only paints the link amber when
    there is no port/power data to judge it directly."""
    h = health.combine([a_end, b_end])
    stats = {"a": a.mon_status if a else "unmonitored", "b": b.mon_status if b else "external"}
    if h.level == "down":
        return Verdict("down", "DOWN", "DOWN", h.reason)
    down_nodes = [n for n in (a, b) if n is not None and n.mon_status == "down"]
    if down_nodes:
        reason = "; ".join(_node_note(n, "DOWN: no responde por SNMP") for n in down_nodes)
        return Verdict("down", "DOWN", "DOWN", reason)
    if h.level == "degraded":
        return Verdict("degraded", "DEGRADADO", h.headline(), h.reason)
    both_data = a_end.level != "na" and b_end.level != "na" and b is not None
    base = edge_state(
        stats["a"], stats["b"], active=active, both_sides=both_sides, known=b is not None
    )
    warning_nodes = [n for n in (a, b) if n is not None and n.mon_status == "warning"]
    unmonitored = [n for n in (a, b) if n is not None and n.mon_status == "unmonitored"]
    if both_data and h.level == "ok" and not unmonitored:  # (an unmonitored node stays grey)
        # judged by its own ports: a node WARNING that is not the link's does not colour it
        reasons = []
        if not active:
            reasons.append("LLDP perdido: el vecino dejó de verse")
        if not both_sides:
            reasons.append("visto por un solo extremo")
        if reasons:
            return Verdict("warn", "DUDOSO", "DUDOSO", "; ".join(reasons))
        note = "; ".join(_node_note(n, "en WARNING, ajeno al enlace") for n in warning_nodes)
        return Verdict("ok", "OK", "OK", note)
    if base == "warn":
        reasons = [_node_note(n, "en WARNING") for n in warning_nodes]
        if not active:
            reasons.append("LLDP perdido: el vecino dejó de verse")
        if not both_sides:
            reasons.append("visto por un solo extremo")
        if warning_nodes:
            reasons.append("sin datos de puerto ni potencia para juzgar el enlace directamente")
        return Verdict("warn", "DUDOSO", "DUDOSO", "; ".join(r for r in reasons if r))
    if base == "unknown":
        if b is None:
            why = "vecino fuera de zt-nms: sin datos del otro extremo"
        else:
            unmon = [n for n in (a, b) if n is not None and n.mon_status == "unmonitored"]
            why = (
                "; ".join(_node_note(n, "sin monitorear") for n in unmon)
                if unmon
                else "sin datos de puerto ni potencia"
            )
        return Verdict("unknown", "SIN DATOS", "SIN DATOS", why)
    return Verdict("ok", "OK", "OK", "sin datos de puerto: solo el estado de los nodos y LLDP")


async def neighbour_verdict(db: AsyncSession, row: LldpNeighbor, limits: health.Limits) -> Verdict:
    """The same verdict as the graph, for the link panel (one stored LLDP row)."""
    a = await db.get(Node, row.node_id)
    b = await db.get(Node, row.remote_node_id) if row.remote_node_id else None
    ends = await health.load_ends(db, [n for n in (row.node_id, row.remote_node_id) if n])
    reverse = (
        (
            await db.execute(
                select(LldpNeighbor.id).where(
                    LldpNeighbor.node_id == row.remote_node_id,
                    LldpNeighbor.remote_node_id == row.node_id,
                )
            )
        ).first()
        is not None
        if row.remote_node_id
        else True  # a neighbour outside zt-nms cannot report back: not "seen by one end"
    )
    return judge(
        a,
        b,
        health.end_health(ends, row.node_id, row.local_if, limits),
        health.end_health(ends, row.remote_node_id, row.remote_if, limits),
        active=row.state == "active",
        both_sides=reverse,
    )


async def _map_evidence(db: AsyncSession, nodes: dict[int, Node]) -> dict[int, dict[str, Any]]:
    if not nodes:
        return {}
    ids = list(nodes)
    alerts: dict[int, dict[str, int]] = defaultdict(dict)
    for nid, severity, count in await db.execute(
        select(Alert.node_id, Alert.severity, func.count())
        .where(Alert.node_id.in_(ids), Alert.state != "resolved")
        .group_by(Alert.node_id, Alert.severity)
    ):
        if nid is not None:
            alerts[nid][severity] = count
    samples = {}
    for nid, last_sample, scheduled in await db.execute(
        select(
            CatalogItem.node_id,
            func.max(MonitoredItem.last_at),
            func.count().filter(CatalogItem.category.not_in(weekly.CRITICAL)),
        )
        .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .where(CatalogItem.node_id.in_(ids), MonitoredItem.enabled.is_(True))
        .group_by(CatalogItem.node_id)
    ):
        samples[nid] = (last_sample, scheduled)
    layers = {
        policy.scope_key(p): p.settings
        for p in await db.scalars(select(Policy).where(Policy.settings.op("?")("poll_window")))
    }
    named = await monpolicy.collection_layers(db)
    now = datetime.now(UTC)
    result = {}
    for nid, node in nodes.items():
        sample, scheduled = samples.get(nid, (None, 0))
        layers[("named", nid)] = monpolicy.linked_windows(
            named, nid, node.site_id, node.role, node.vendor, (node.attrs or {}).get("import_batch")
        )
        _, window = policy.inherited_value(layers, nid, node.site_id, node.role, "poll_window")
        result[nid] = {
            "alerts": alerts[nid],
            "sample_at": sample.isoformat() if sample else None,
            "checked_at": node.mon_status_at.isoformat() if node.mon_status_at else None,
            "collection_closed": bool(scheduled and not weekly.permits(window, now)),
        }
    return result


async def build_graph(
    db: AsyncSession, flt: Filters, limits: health.Limits | None = None, *, map_view: bool = False
) -> dict[str, Any]:
    limits = limits or health.Limits()
    sites = {s.id: s for s in (await db.execute(select(Site))).scalars()}
    nodes = {
        n.id: n for n in (await db.execute(select(Node).where(Node.origin != "internal"))).scalars()
    }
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
                    "functional_role": "external",
                    "functional_label": "Vecino externo",
                    "role_source": "discovered",
                    "role_source_label": "Identificación descubierta",
                    "role_evidence": "Vecindad LLDP",
                    "location_type": None,
                    "location_name": None,
                    "seen_by": [],
                },
            )["seen_by"].append(nodes[r.node_id].label)
        key = port_pair(a, r.local_if, b, r.remote_if)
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
            if n is None or (flt.hide_transport and ln.kind == "transport"):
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
                ln.kind, ln.confidence, ln.id, ln.evidence,
            )  # fmt: skip

    evidence = await _map_evidence(db, nodes) if map_view else {}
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
                    **evidence.get(n.id, {}),
                    **classify(n, site),
                    "site_id": n.site_id,
                    "role": n.role,
                    "family": n.family,
                    "tipo": n.tipo,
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
    link_health: dict[int, tuple[health.Health, health.Health]] = {}
    for e in edges.values():
        if e.kind != "lldp" or e.a not in status_of or (e.b not in status_of and e.b not in ghosts):
            continue
        a_node = int(e.a[1:]) if e.a[0] == "n" else None
        b_node = int(e.b[1:]) if e.b[0] == "n" else None
        a_end = health.end_health(ends, a_node, e.a_if, limits)
        b_end = health.end_health(ends, b_node, e.b_if, limits)
        h = health.combine([a_end, b_end])
        link_health[min(e.neighbour_ids)] = (a_end, b_end)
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
        if e.kind in ("descriptor", "transport"):
            out_edges.append(
                {
                    "data": {
                        "id": f"d{e.link_id}",
                        "link_id": e.link_id,
                        "neighbour_id": 0,
                        "kind": e.kind,
                        "layer": "transport" if e.kind == "transport" else "network",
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
                    "classes": f"inferred {e.kind}",
                }
            )
            continue
        both = len(e.directions) == 2
        a_end, b_end = link_health.get(
            min(e.neighbour_ids), (health.Health("na", ""), health.Health("na", ""))
        )
        verdict = judge(
            nodes.get(int(e.a[1:])) if e.a[0] == "n" else None,
            nodes.get(int(e.b[1:])) if e.b[0] == "n" else None,
            a_end,
            b_end,
            active=e.active,
            both_sides=both or e.b.startswith("x"),
        )
        state, status = verdict.state, verdict.status
        h = health.combine([a_end, b_end])
        headline = verdict.headline
        tip = f"{headline} — {verdict.reason}" if verdict.reason else headline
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
                    "health": {
                        **health.as_dict(h),
                        "status": status,
                        "headline": headline,
                        "reason": verdict.reason,
                    },
                    "tip": f"{e.a_if} ↔ {e.b_if}: {tip}",
                    "kind": "lldp",
                    "layer": "network",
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
        (
            await db.execute(
                select(Node.mon_status, func.count())
                .where(Node.origin != "internal")
                .group_by(Node.mon_status)
            )
        ).all()
    )
    return {s: int(rows.get(s, 0)) for s in STATUSES}
