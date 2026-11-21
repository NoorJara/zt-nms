"""Site / node validator, minimal version of M5 (ADR-033; M6 replaces it with the rules engine).

Reads LIVE over SNMP what M4 already discovered (the catalog items' OIDs) and joins it with the
LLDP neighbourhoods learned by CLI (E2). Nothing is stored. Steps, with the database used only in
the first and last ones (a session is not shared between concurrent reads):

1. ``plan``     load nodes, neighbours, components and catalog items; decide the OIDs to read.
2. ``read``     one SNMP session per node, in parallel with a cap; counters are sampled twice.
3. ``evaluate`` pure judgement (``evaluate.py``) and the response tree.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.models import CatalogItem, LldpNeighbor, Node, NodeComponent, Site
from ztnms.modules.cli.parsers.lldp import canon_if
from ztnms.modules.snmp.client import SnmpClient, SnmpError
from ztnms.modules.validators import evaluate as ev
from ztnms.modules.validators.evaluate import Level
from ztnms.modules.validators.limits import Limits, load_limits

IF_ADMIN_COLUMN = "1.3.6.1.2.1.2.2.1.7."  # IF-MIB ifAdminStatus.<ifIndex>: standard, status only
BASE_METRICS = {"sys.uptime", "cpu.usage", "mem.usage", "mem.used"}
IF_METRICS = {
    "if.oper_status",
    "if.in_errors",
    "if.out_errors",
    "if.in_discards",
    "if.out_discards",
}
COUNTERS = {"if.in_errors", "if.out_errors", "if.in_discards", "if.out_discards"}
OPTIC_METRICS = {"optic.rx_power", "optic.tx_power"}
MPLS_METRICS = {"mpls.ldp_session_state", "mpls.tunnel_oper_status", "mpls.pw_oper_status"}
PDU_SIZE = 20

Value = int | str | None


class ValidationError(Exception):
    """The scope asked for does not exist."""


@dataclass(slots=True)
class ReadJob:
    node: Node
    profile: Any  # inv.SnmpProfile | None
    oids: list[str]
    counter_oids: list[str]
    sample_s: float
    timeout_s: float = 3.0
    retries: int = 1
    deadline_s: float = 30.0


@dataclass(slots=True)
class NodeLive:
    reachable: bool
    error: str | None = None
    monitored: bool = True  # False: no SNMP credential applies, nothing was tried
    first: dict[str, Value] = field(default_factory=dict)
    second: dict[str, Value] = field(default_factory=dict)
    read_at: datetime | None = None


Reader = Callable[[ReadJob], Awaitable[NodeLive]]


def norm_oid(oid: str) -> str:
    return oid.strip().lstrip(".")


async def snmp_reader(job: ReadJob) -> NodeLive:
    """The real reader: GET in PDUs of 20 OIDs; counters read a second time after ``sample_s``."""
    if job.profile is None:
        return NodeLive(False, "sin credencial SNMP", monitored=False)
    live = NodeLive(True)

    async def pull(client: SnmpClient, oids: Sequence[str], out: dict[str, Value]) -> None:
        for i in range(0, len(oids), PDU_SIZE):
            got = await client.get(list(oids[i : i + PDU_SIZE]))
            out.update({norm_oid(k): v for k, v in got.items()})

    async def run() -> None:
        async with SnmpClient(
            str(job.node.mgmt_ip), job.profile, timeout=job.timeout_s, retries=job.retries
        ) as client:
            await pull(client, job.oids, live.first)
            if job.counter_oids and job.sample_s > 0:
                await asyncio.sleep(job.sample_s)
                await pull(client, job.counter_oids, live.second)

    try:
        await asyncio.wait_for(run(), job.deadline_s)
    except SnmpError as exc:
        live.error = exc.message
    except (TimeoutError, OSError):
        live.error = "tiempo de espera agotado"
    if live.error:
        live.reachable = bool(live.first)
    return live


# --- plan ---------------------------------------------------------------------------------------


@dataclass(slots=True)
class Endpoint:
    node_id: int | None
    if_name: str | None
    comp: NodeComponent | None = None


@dataclass(slots=True)
class LinkPlan:
    neighbour: LldpNeighbor
    local: Endpoint
    remote: Endpoint


@dataclass(slots=True)
class NodePlan:
    node: Node
    full: bool  # CPU/RAM/uptime and MPLS too (nodes of the scope); False = interface ends only
    comps: dict[int, NodeComponent] = field(default_factory=dict)  # wanted interface components
    items: list[CatalogItem] = field(default_factory=list)
    job: ReadJob | None = None


def _find_comp(index: dict[str, NodeComponent], name: str | None) -> NodeComponent | None:
    return index.get(canon_if(name)) if name else None


def _first_token(text: str | None) -> str:
    return (text or "").split()[0] if (text or "").split() else ""


def _optic_matches(optic: NodeComponent, if_comp: NodeComponent) -> bool:
    mine = canon_if(if_comp.key)
    return mine != "" and mine in {
        canon_if(_first_token(optic.key)),
        canon_if(_first_token(optic.name)),
    }


async def _components(db: AsyncSession, node_ids: set[int]) -> dict[int, list[NodeComponent]]:
    out: dict[int, list[NodeComponent]] = {n: [] for n in node_ids}
    rows = await db.execute(
        select(NodeComponent).where(
            NodeComponent.node_id.in_(node_ids),
            NodeComponent.kind.in_(("interface", "optic")),
            NodeComponent.valid_to.is_(None),
        )
    )
    for c in rows.scalars():
        out[c.node_id].append(c)
    return out


def _if_index(comps: list[NodeComponent]) -> dict[str, NodeComponent]:
    index: dict[str, NodeComponent] = {}
    for c in comps:
        if c.kind != "interface":
            continue
        for text in (c.key, c.name, (c.attrs or {}).get("descr")):
            if text:
                index.setdefault(canon_if(str(text)), c)
    return index


async def plan(
    db: AsyncSession,
    settings: Settings,
    scope_nodes: list[Node],
    limits: Limits,
    *,
    include_stale: bool = False,
    link_ids: set[int] | None = None,
) -> tuple[dict[int, NodePlan], list[LinkPlan], dict[int, list[NodeComponent]]]:
    scope_ids = {n.id for n in scope_nodes}
    state = ("active",) if not include_stale else ("active", "stale")
    stmt = (
        select(LldpNeighbor)
        .where(LldpNeighbor.node_id.in_(scope_ids), LldpNeighbor.state.in_(state))
        .order_by(LldpNeighbor.node_id, LldpNeighbor.local_if)
    )
    if link_ids is not None:
        stmt = stmt.where(LldpNeighbor.id.in_(link_ids))
    neighbours = list((await db.execute(stmt)).scalars())
    all_ids = scope_ids | {n.remote_node_id for n in neighbours if n.remote_node_id}
    nodes: dict[int, Node] = {n.id: n for n in scope_nodes}
    for missing in all_ids - set(nodes):
        node = await db.get(Node, missing)
        if node is not None:
            nodes[node.id] = node
    comps = await _components(db, set(nodes))
    indexes = {nid: _if_index(c) for nid, c in comps.items()}
    # a single-link reading skips CPU/RAM/MPLS: only the interface ends are read
    plans = {
        nid: NodePlan(n, full=nid in scope_ids and link_ids is None) for nid, n in nodes.items()
    }

    links: list[LinkPlan] = []
    for n in neighbours:
        local = Endpoint(n.node_id, n.local_if, _find_comp(indexes.get(n.node_id, {}), n.local_if))
        remote = Endpoint(n.remote_node_id, n.remote_if)
        if n.remote_node_id is not None and n.remote_node_id in indexes:
            remote.comp = _find_comp(indexes[n.remote_node_id], n.remote_if)
        for ep in (local, remote):
            if ep.node_id is not None and ep.comp is not None:
                plans[ep.node_id].comps[ep.comp.id] = ep.comp
        links.append(LinkPlan(n, local, remote))

    # catalog items to read, per node
    items = (
        (
            await db.execute(
                select(CatalogItem).where(
                    CatalogItem.node_id.in_(set(nodes)), CatalogItem.gone_at.is_(None)
                )
            )
        )
        .scalars()
        .all()
    )
    optic_by_comp: dict[int, NodeComponent] = {}
    for comp_list in comps.values():
        for oc in (c for c in comp_list if c.kind == "optic"):
            optic_by_comp[oc.id] = oc
    for it in items:
        if (it.attrs or {}).get("source") == "cli":
            continue
        p = plans[it.node_id]
        if it.metric_key in BASE_METRICS | MPLS_METRICS:
            if p.full:
                p.items.append(it)
        elif it.metric_key in IF_METRICS and it.component_id in p.comps:
            p.items.append(it)
        elif it.metric_key in OPTIC_METRICS and it.component_id in optic_by_comp:
            optic = optic_by_comp[it.component_id]
            if any(_optic_matches(optic, c) for c in p.comps.values()):
                p.items.append(it)
    box = SecretBox(settings.secret_key)
    cap = limits.live.max_items_per_node
    for p in plans.values():
        p.items = p.items[:cap]
        oids = [norm_oid(i.oid) for i in p.items]
        for c in p.comps.values():
            if c.snmp_index:
                oids.append(IF_ADMIN_COLUMN + str(c.snmp_index))
        counters = [norm_oid(i.oid) for i in p.items if i.metric_key in COUNTERS]
        try:
            eff = await inv.effective_profile(
                db,
                box,
                node_cred_id=p.node.snmp_credential_id,
                site_id=p.node.site_id,
                role=p.node.role,
            )
        except CryptoError:
            eff = None
        p.job = ReadJob(
            p.node,
            eff.profile if eff else None,
            sorted(set(oids)),
            sorted(set(counters)),
            limits.errors.sample_seconds,
            deadline_s=limits.live.deadline_seconds,
        )
    return plans, links, comps


# --- evaluate -----------------------------------------------------------------------------------


def _num(value: Value) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _scaled(item: CatalogItem, value: Value) -> float | None:
    num = _num(value)
    attrs = item.attrs or {}
    if num is None or "scale_from" in attrs:
        return None  # SI scale kept in other columns: not available live in M5
    return num * float(attrs["scale"]) if "scale" in attrs else num


def _end_view(
    ep: Endpoint,
    plans: dict[int, NodePlan],
    lives: dict[int, NodeLive],
    comps: dict[int, list[NodeComponent]],
    limits: Limits,
) -> dict[str, Any]:
    """One end of a link: state, optics, errors and the verdict."""
    if ep.node_id is None:
        return {
            "node_id": None,
            "node": None,
            "interface": ep.if_name,
            "monitored": False,
            "reading": "Sin nodo en inventario",
            "rx_dbm": None,
            "tx_dbm": None,
            "rx_level": None,
            "tx_level": None,
            "errors": {},
            "errors_growing": None,
            "admin": None,
            "oper": None,
            "level": Level.UNKNOWN.value,
            "notes": ["vecino no monitoreado en zt-nms"],
        }
    p = plans[ep.node_id]
    live = lives.get(ep.node_id, NodeLive(False, "sin lectura"))
    view: dict[str, Any] = {
        "node_id": p.node.id,
        "node": p.node.label,
        "interface": ep.if_name,
        "read_at": live.read_at,
        "monitored": True,
        "reading": "Completa",
        # always present (None when the interface has no optics): templates never see a gap
        "rx_dbm": None,
        "tx_dbm": None,
        "rx_level": None,
        "tx_level": None,
        "errors": {},
        "errors_growing": None,
        "admin": None,
        "oper": None,
    }
    if ep.comp is None:
        view.update(
            level=Level.UNKNOWN.value,
            reading="Sin datos de interfaz",
            notes=["interfaz no encontrada en el inventario"],
        )
        return view
    view["interface"] = ep.comp.key
    values = live.first
    admin = (
        _num(values.get(IF_ADMIN_COLUMN + str(ep.comp.snmp_index))) if ep.comp.snmp_index else None
    )
    oper: float | None = None
    rx_lv = tx_lv = Level.UNKNOWN
    errors: dict[str, int | None] = {}
    growing: bool | None = None
    for it in p.items:
        if it.metric_key == "if.oper_status" and it.component_id == ep.comp.id:
            oper = _num(values.get(norm_oid(it.oid)))
        elif it.metric_key in COUNTERS and it.component_id == ep.comp.id:
            first = _num(values.get(norm_oid(it.oid)))
            second = _num(live.second.get(norm_oid(it.oid)))
            errors[it.metric_key] = int(first) if first is not None else None
            if first is not None and second is not None:
                growing = bool(growing) or second > first
            elif growing is None and live.reachable:
                growing = None
        elif it.metric_key in OPTIC_METRICS:
            optic = next((c for c in comps[ep.node_id] if c.id == it.component_id), None)
            if optic is None or not _optic_matches(optic, ep.comp):
                continue
            dbm = _scaled(it, values.get(norm_oid(it.oid)))
            direction = "rx" if it.metric_key == "optic.rx_power" else "tx"
            base = getattr(limits.optical_power, direction)
            lv = ev.classify_power(
                dbm, ev.effective_limits(base, (it.attrs or {}).get("thresholds"))
            )
            view[f"{direction}_dbm"] = None if dbm is None else round(dbm, 2)
            view[f"{direction}_level"] = lv.value
            if direction == "rx":
                rx_lv = lv
            else:
                tx_lv = lv
    level, notes = ev.classify_endpoint(
        admin=int(admin) if admin is not None else None,
        oper=int(oper) if oper is not None else None,
        rx=rx_lv,
        tx=tx_lv,
        errors_growing=growing,
    )
    if not live.monitored:
        view["reading"] = "Sin credencial SNMP"
        level, notes = Level.UNKNOWN, [live.error or "acceso SNMP sin configurar"]
    elif not live.reachable:
        view["reading"] = "Fallida"
        level, notes = Level.UNKNOWN, [live.error or "sin respuesta SNMP"]
    elif live.error:
        view["reading"] = "Parcial"
        notes.append(live.error)
    elif oper is None or admin is None or any(value is None for value in errors.values()):
        view["reading"] = "Parcial"
        notes.append("Estado o contadores sin valor en los OIDs disponibles")
    if view["rx_dbm"] is None and view["tx_dbm"] is None:
        notes.append("Potencias sin valor para este puerto")
    view.update(
        admin=ev.status_name(int(admin)) if admin is not None else None,
        oper=ev.status_name(int(oper)) if oper is not None else None,
        errors=errors,
        errors_growing=growing,
        level=level.value,
        notes=notes,
    )
    return view


def _node_view(
    p: NodePlan, live: NodeLive, links: list[dict[str, Any]], limits: Limits
) -> dict[str, Any]:
    values = live.first
    cpu_vals = [
        v
        for it in p.items
        if it.metric_key == "cpu.usage"
        if (v := _scaled(it, values.get(norm_oid(it.oid)))) is not None
    ]
    mem_vals = [
        v
        for it in p.items
        if it.metric_key == "mem.usage"
        if (v := _scaled(it, values.get(norm_oid(it.oid)))) is not None
    ]
    up_vals = [
        v
        for it in p.items
        if it.metric_key == "sys.uptime"
        if (v := _scaled(it, values.get(norm_oid(it.oid)))) is not None
    ]
    cpu = max(cpu_vals) if cpu_vals else None
    mem = max(mem_vals) if mem_vals else None
    uptime = int(up_vals[0]) if up_vals else None
    mpls = _mpls(p, values)
    status, reasons = ev.node_status(
        reachable=live.reachable,
        monitored=live.monitored,
        levels=[Level(lk["level"]) for lk in links],
        mpls_down=mpls["down_total"],
        cpu=cpu,
        mem=mem,
        cpu_warn=limits.load.cpu_warn_percent,
        mem_warn=limits.load.mem_warn_percent,
    )
    return {
        "id": p.node.id,
        "name": p.node.label,
        "mgmt_ip": str(p.node.mgmt_ip),
        "vendor": p.node.vendor,
        "model": p.node.model,
        "status": status,
        "reasons": reasons,
        "reachable": live.reachable,
        "monitored": live.monitored,
        "error": live.error,
        "stored_status": p.node.mon_status,
        "cpu_percent": None if cpu is None else round(cpu, 1),
        "ram_percent": None if mem is None else round(mem, 1),
        "uptime_s": uptime,
        "links": links,
        "mpls": mpls,
    }


def _mpls(p: NodePlan, values: dict[str, Value]) -> dict[str, Any]:
    groups: dict[str, tuple[str, Callable[[int], bool]]] = {
        "ldp_sessions": ("mpls.ldp_session_state", lambda c: c == ev.LDP_OPERATIONAL),
        "tunnels": ("mpls.tunnel_oper_status", lambda c: c == ev.UP),
        "pseudowires": ("mpls.pw_oper_status", lambda c: c == ev.UP),
    }
    out: dict[str, Any] = {}
    down_total = 0
    for name, (metric, is_up) in groups.items():
        read = [_num(values.get(norm_oid(it.oid))) for it in p.items if it.metric_key == metric]
        have = [int(v) for v in read if v is not None]
        up = sum(1 for c in have if is_up(c))
        out[name] = {"up": up, "down": len(have) - up, "total": len(read)} if read else None
        down_total += len(have) - up
    out["down_total"] = down_total
    out["discovered"] = any(v is not None for k, v in out.items() if k != "down_total")
    return out


async def validate_nodes(
    db: AsyncSession,
    settings: Settings,
    scope_nodes: list[Node],
    *,
    reader: Reader = snmp_reader,
    limits: Limits | None = None,
    include_stale: bool = False,
    link_ids: set[int] | None = None,
) -> dict[str, Any]:
    limits = limits or load_limits()
    plans, link_plans, comps = await plan(
        db, settings, scope_nodes, limits, include_stale=include_stale, link_ids=link_ids
    )
    sem = asyncio.Semaphore(limits.live.parallel_nodes)

    async def one(nid: int) -> tuple[int, NodeLive]:
        job = plans[nid].job
        if job is None:
            return nid, NodeLive(False, "sin plan de lectura")
        async with sem:
            live = await reader(job)
            live.read_at = datetime.now(UTC) if live.monitored else None
            return nid, live

    lives = dict(await asyncio.gather(*(one(nid) for nid in plans)))
    scope_ids = [n.id for n in scope_nodes]
    per_node: dict[int, list[dict[str, Any]]] = {nid: [] for nid in scope_ids}
    for lp in link_plans:
        local = _end_view(lp.local, plans, lives, comps, limits)
        remote = _end_view(lp.remote, plans, lives, comps, limits)
        remote["sys_name"] = lp.neighbour.remote_sys_name
        remote["chassis_id"] = lp.neighbour.remote_chassis_id
        level = ev.worst([Level(local["level"]), Level(remote["level"])])
        per_node[lp.local.node_id or 0].append(
            {
                "lldp_state": lp.neighbour.state,
                "local": local,
                "remote": remote,
                "level": level.value,
            }
        )
    sites = {s.id: s for s in (await db.execute(select(Site))).scalars()}
    nodes_out = [_node_view(plans[nid], lives[nid], per_node[nid], limits) for nid in scope_ids]
    for entry, nid in zip(nodes_out, scope_ids, strict=True):
        site = sites.get(plans[nid].node.site_id)
        entry["site"] = site.name if site else None
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "source": "SNMP en vivo (potencias, interfaces, MPLS) y observaciones LLDP guardadas",
        "nodes": nodes_out,
    }


async def validate_site(
    db: AsyncSession, settings: Settings, site: str, **kw: Any
) -> dict[str, Any]:
    row = (
        await db.execute(
            select(Site).where(
                func.lower(Site.name) == site.strip().lower(),
                Site.attrs["internal"].astext.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row is None and site.strip().isdigit():
        row = await db.get(Site, int(site))
    if row is None:
        raise ValidationError(f"Sitio no encontrado: {site!r}")
    nodes = list(
        (
            await db.execute(
                select(Node).where(Node.site_id == row.id).order_by(Node.sys_name, Node.mgmt_ip)
            )
        ).scalars()
    )
    result = await validate_nodes(db, settings, nodes, **kw)
    result.update(
        scope="site",
        site={"id": row.id, "name": row.name},
        status=ev.site_status(n["status"] for n in result["nodes"]),
    )
    return result


async def validate_node(
    db: AsyncSession, settings: Settings, node_id: int, **kw: Any
) -> dict[str, Any]:
    node = await db.get(Node, node_id)
    if node is None:
        raise ValidationError(f"Nodo no encontrado: {node_id}")
    result = await validate_nodes(db, settings, [node], **kw)
    result.update(scope="node", status=result["nodes"][0]["status"])
    return result
