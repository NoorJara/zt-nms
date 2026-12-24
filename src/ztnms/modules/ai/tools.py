"""Fixed, bounded, read-only tools of the operational assistant (M15).

Each tool reads data zt-nms already saved (or, for transport, the cached read-only graph) and
returns evidence plus structured facts. There is no free SQL or Cypher, no shell and no command to
a device: the set of tools is the closed table ``TOOLS`` and every parameter is an id or a code
validated before use. A tool that is not permitted, or whose module is off, returns a ``denied``
reason and the report says so instead of guessing.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import doc_search, impact
from ztnms.core.alert_query import AlertFilter
from ztnms.core.config import Settings
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.models import (
    Alert,
    AppSetting,
    CatalogItem,
    LldpNeighbor,
    MonitoredItem,
    Node,
    NodeComponent,
    Site,
    TopologyLink,
)
from ztnms.core.roles import UserRole
from ztnms.i18n import translate_text
from ztnms.modules.ai import evidence as numeric
from ztnms.modules.ai import safety
from ztnms.modules.ai.model import IMPORTED, INFERRED, OBSERVED, Evidence

OSPF_SETTING = "ai.ospf_snapshot"  # a saved capture (topology.ospf.Snapshot JSON); no live query
TRANSPORT_TIMEOUT_S = 8.0
MAX_ROWS = 20


@dataclass(slots=True)
class Ctx:
    """What a tool may use. ``permissions`` maps a permission name to its minimum role."""

    db: AsyncSession
    role: UserRole
    permissions: dict[str, UserRole]
    modules: frozenset[str]
    settings: Settings | None = None
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    # the scope the operator chose: tools that honour it cannot answer outside it
    site_id: int | None = None
    node_id: int | None = None
    scope_words: str = "toda la red"  # how that scope is said in a sentence
    alert_filter: AlertFilter | None = None  # the operator's filter: the alerts tool keeps it
    actor: Any = None  # who asks (audit of a console read); None: the system
    _n: int = 0

    def can(self, permission: str) -> bool:
        needed = self.permissions.get(permission)
        return needed is not None and self.role.at_least(needed)

    def ev(
        self,
        tool: str,
        kind: str,
        text_: str,
        source: str,
        at: datetime | None = None,
        *,
        age_s: int | None = None,
        href: str | None = None,
        suspicious: bool = False,
    ) -> Evidence:
        self._n += 1
        if age_s is None and at is not None:
            age_s = max(0, int((self.now - at).total_seconds()))
        return Evidence(f"E{self._n}", tool, kind, text_, source, at, age_s, href, suspicious)


@dataclass(slots=True)
class Out:
    """A tool's result. ``facts`` are plain values the reasoner reads; ``missing`` lists what the
    tool could not establish; ``denied`` is set when the tool did not run."""

    tool: str
    evidence: list[Evidence] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    denied: str | None = None


def age_text(age_s: int | None) -> str:
    if age_s is None:
        return "sin fecha"
    if age_s < 90:
        return f"hace {age_s} s"
    if age_s < 5400:
        return f"hace {age_s // 60} min"
    if age_s < 172800:
        return f"hace {age_s // 3600} h"
    return f"hace {age_s // 86400} d"


def node_name(node: Node) -> str:
    return f"{node.shown_name or 'nombre pendiente'} ({node.mgmt_ip})"


def _page(node: Node) -> str:
    return f"/inventory/nodes/{node.id}/data"


# --- inventory and availability ----------------------------------------------------------------


async def inventory(ctx: Ctx, node: Node) -> Out:
    out = Out("inventory")
    site = await ctx.db.get(Site, node.site_id)
    siblings = (
        await ctx.db.execute(
            select(Node.mon_status, Node.mon_status_at).where(
                Node.site_id == node.site_id, Node.origin != "internal"
            )
        )
    ).all()
    counts: dict[str, int] = {}
    for status, _ in siblings:
        counts[status] = counts.get(status, 0) + 1
    names = [x for x in (node.vendor, node.family or node.model, node.os_version) if x]
    detail = " ".join(names) if names else "equipo sin identificar por el discovery"
    where = (
        f"{site.name} ({site.nemonico})" if site and site.nemonico else (site.name if site else "")
    )
    out.evidence.append(
        ctx.ev(
            "inventory",
            OBSERVED,
            f"{node_name(node)}: {detail}; sitio {where}; rol {node.role}.",
            "node",
            None,
            age_s=None,
            href=_page(node),
        )
    )
    out.facts.update(
        node=node_name(node),
        site=where,
        site_id=node.site_id,
        site_counts=counts,
        site_total=len(siblings),
        role=node.role,
    )
    if not names:
        out.missing.append("El equipo no tiene identificación de fabricante o modelo.")
    return out


async def availability(ctx: Ctx, node: Node) -> Out:
    out = Out("availability")
    status, at = node.mon_status, node.mon_status_at
    out.facts.update(status=status, fail_count=node.mon_fail_count)
    if status == "unmonitored" or at is None:
        out.missing.append("El nodo no tiene un chequeo de disponibilidad reciente.")
        return out
    text_ = f"Chequeo de alcanzabilidad: {status}"
    if node.mon_fail_count:
        text_ += f", {node.mon_fail_count} fallos consecutivos"
    if node.mon_detail:
        text_ += f" ({safety.clean(node.mon_detail)[:120]})"
    e = ctx.ev("availability", OBSERVED, text_ + ".", "node.mon_status", at, href=_page(node))
    out.evidence.append(e)
    out.facts.update(age_s=e.age_s, last_ok_at=node.mon_last_ok_at)
    return out


async def collection(ctx: Ctx, node: Node) -> Out:
    out = Out("collection")
    rows = (
        await ctx.db.execute(
            select(
                CatalogItem.metric_key,
                MonitoredItem.interval_s,
                MonitoredItem.last_at,
                MonitoredItem.last_error,
            )
            .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
            .where(
                CatalogItem.node_id == node.id, MonitoredItem.enabled, CatalogItem.gone_at.is_(None)
            )
        )
    ).all()
    total = len(rows)
    errors = [r for r in rows if r.last_error]
    stale = [
        r
        for r in rows
        if not r.last_error
        and (r.last_at is None or ctx.now - r.last_at > timedelta(seconds=3 * r.interval_s))
    ]
    out.facts.update(total=total, errors=len(errors), stale=len(stale))
    if not total:
        out.missing.append("El nodo no tiene ítems en monitoreo: no hay muestras que consultar.")
        return out
    newest = max((r.last_at for r in rows if r.last_at), default=None)
    sample = ", ".join(sorted({r.metric_key for r in [*errors, *stale]})[:5])
    e = ctx.ev(
        "collection",
        OBSERVED,
        f"Recolección: {total} ítems activos, {len(errors)} con error de lectura y {len(stale)} "
        f"sin muestra reciente" + (f" ({sample})." if sample else "."),
        "monitored_item",
        newest,
        href=_page(node),
    )
    out.evidence.append(e)
    return out


async def interfaces(ctx: Ctx, node: Node) -> Out:
    out = Out("interfaces")
    rows = (
        await ctx.db.execute(
            select(
                CatalogItem.instance,
                NodeComponent.key,
                MonitoredItem.last_text,
                MonitoredItem.last_at,
                MonitoredItem.interval_s,
            )
            .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
            .outerjoin(NodeComponent, NodeComponent.id == CatalogItem.component_id)
            .where(
                CatalogItem.node_id == node.id,
                CatalogItem.metric_key == "if.oper_status",
                MonitoredItem.enabled,
                CatalogItem.gone_at.is_(None),
            )
            .order_by(NodeComponent.key)
            .limit(500)
        )
    ).all()
    down = [r for r in rows if r.last_text and r.last_text != "up"]
    out.facts.update(total=len(rows), down=[], up=sum(1 for r in rows if r.last_text == "up"))
    if not rows:
        out.missing.append("No hay estado operativo de interfaces en monitoreo.")
        return out
    for r in down[:MAX_ROWS]:
        name = safety.clean(r.key or r.instance)
        e = ctx.ev(
            "interfaces",
            OBSERVED,
            f"Interfaz {name}: estado operativo {r.last_text}.",
            "monitored_item.last_text",
            r.last_at,
            href=_page(node),
        )
        out.evidence.append(e)
        out.facts["down"].append({"name": name, "state": r.last_text, "ref": e.id})
    if not down:
        newest = max((r.last_at for r in rows if r.last_at), default=None)
        out.evidence.append(
            ctx.ev(
                "interfaces",
                OBSERVED,
                f"{len(rows)} interfaces monitoreadas, ninguna caída.",
                "monitored_item.last_text",
                newest,
                href=_page(node),
            )
        )
    out.facts["down_total"] = len(down)
    return out


async def anomaly(ctx: Ctx, item_id: int) -> Out:
    out = Out("anomaly")
    data = await anomaly_for_item(ctx.db, item_id)
    out.facts.update(data)
    if data is None or data.get("state") is None:
        out.missing.append("El ítem pedido no existe o no está activo.")
        return out
    at = datetime.fromisoformat(data["at"]) if data.get("at") else None
    if data["state"] == "insufficient":
        out.missing.append(
            f"Anomalía de {data['metric']}: {data.get('reason', 'datos insuficientes')}"
        )
        return out
    if data["state"] == "departure":
        msg = (
            f"{data['metric']}: valor {data['current']:g} fuera de lo habitual "
            f"(media {data['mean']:g}, z = {data['score']:.1f}) sobre {data['n']} muestras."
        )
    else:
        msg = f"{data['metric']}: valor dentro de la referencia de {data['n']} muestras."
    consensus = data.get("consensus")
    if consensus in ("departure", "normal", "mixed"):
        agree = sum(m["state"] == "departure" for m in data.get("methods", []))
        ran = sum(m["state"] != "insufficient" for m in data.get("methods", []))
        msg += (
            f" Detectores adicionales (isolation forest, perfil horario): "
            f"{agree} de {ran} ven desvío."
        )
    out.evidence.append(
        ctx.ev(
            "anomaly", OBSERVED, msg, "sample", at, href=f"/inventory/nodes/{data['node_id']}/data"
        )
    )
    return out


async def anomaly_for_item(db: AsyncSession, item_id: int) -> dict[str, Any]:
    """The explainable gauge anomaly of one active item (shared with the analysis page)."""
    target = (
        await db.execute(
            select(
                CatalogItem.id,
                CatalogItem.metric_key,
                CatalogItem.value_type,
                CatalogItem.unit,
                CatalogItem.node_id,
                MonitoredItem.interval_s,
                MonitoredItem.last_error,
            )
            .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
            .where(CatalogItem.id == item_id, MonitoredItem.enabled, CatalogItem.gone_at.is_(None))
        )
    ).one_or_none()
    if target is None:
        return {}
    base = {
        "item_id": item_id,
        "metric": target.metric_key,
        "unit": target.unit,
        "node_id": target.node_id,
        "window_hours": 24,
    }
    if target.value_type != "gauge":
        return {**base, "state": "insufficient", "reason": "Se necesita una serie gauge numérica."}
    now = datetime.now(UTC)
    rows = (
        await db.execute(
            text("""SELECT time, value FROM sample
                    WHERE item_id = :item AND time BETWEEN :start AND :end
                    ORDER BY time DESC LIMIT :limit"""),
            {
                "item": item_id,
                "start": now - timedelta(hours=24),
                "end": now,
                "limit": numeric.MAX_BASELINE + 1,
            },
        )
    ).all()
    last = rows[0] if rows else None
    if last is None:  # nothing in the window: say when it was last read, if ever
        older = await db.scalar(
            text("SELECT max(time) FROM sample WHERE item_id = :item"), {"item": item_id}
        )
        if older is not None:
            return {
                **base,
                "state": "insufficient",
                "n": 0,
                "at": older.isoformat(),
                "reason": "No hay muestras en las últimas 24 h.",
            }
    if last and (target.last_error or now - last.time > timedelta(seconds=3 * target.interval_s)):
        return {
            **base,
            "state": "insufficient",
            "n": len(rows) - 1,
            "at": last.time.isoformat(),
            "reason": "La última muestra es antigua o hay un error de lectura posterior.",
        }
    baseline = [r.value for r in reversed(rows[1:])]
    check = numeric.detect(last.value if last else None, baseline)
    week = (
        await db.execute(
            text("""SELECT extract(hour FROM time)::int AS h, value FROM sample
                    WHERE item_id = :item AND time BETWEEN :start AND :end
                    ORDER BY time DESC LIMIT 5000"""),
            {"item": item_id, "start": now - timedelta(days=7), "end": now - timedelta(hours=1)},
        )
    ).all()
    second_opinions = numeric.ensemble(
        last.value if last else None,
        baseline,
        (last.time if last else now).hour,
        [(int(r.h), float(r.value)) for r in week],
    )
    return {
        **base,
        **asdict(check),
        **second_opinions,
        "at": last.time.isoformat() if last else None,
        "baseline_start": rows[-1].time.isoformat() if len(rows) > 1 else None,
        "baseline_end": rows[1].time.isoformat() if len(rows) > 1 else None,
        "threshold_sigma": numeric.SIGMAS,
    }


# --- alerts, traps, incidents --------------------------------------------------------------


async def alerts(ctx: Ctx, node: Node) -> Out:
    out = Out("alerts")
    site_key = f"trap:loop:{node.site_id}:%"
    rows = (
        (
            await ctx.db.execute(
                select(Alert)
                .where(
                    Alert.state != "resolved",
                    (Alert.node_id == node.id) | Alert.dedup_key.like(site_key),
                )
                .order_by(Alert.opened_at.desc())
                .limit(MAX_ROWS)
            )
        )
        .scalars()
        .all()
    )
    out.facts["open"] = []
    for a in rows:
        loop = a.dedup_key.startswith("trap:loop:")
        kind = "Incidente de lazo L2" if loop else "Alerta"
        # «crítica» and «advertencia» are the words the grounding of a model's claims reads
        severity = {"critical": "crítica", "warning": "de advertencia", "info": "informativa"}
        state = {"active": "pendiente", "acknowledged": "reconocida"}
        e = ctx.ev(
            "alerts",
            OBSERVED,
            f"{kind} {severity.get(a.severity, a.severity)} «{safety.clean(a.title)}» "
            f"({state.get(a.state, a.state)}), abierta; última evidencia en esta alerta.",
            "alert",
            a.last_seen_at,
            href="/m/alerting/",
        )
        out.evidence.append(e)
        out.facts["open"].append({"ref": e.id, "severity": a.severity, "loop": loop})
    return out


async def traps(ctx: Ctx, node: Node) -> Out:
    out = Out("traps")
    rows = (
        await ctx.db.execute(
            text("""SELECT time, severity, message FROM alert_event
                    WHERE node_id = :node AND kind = 'trap' AND time > :since
                    ORDER BY time DESC LIMIT 10"""),
            {"node": node.id, "since": ctx.now - timedelta(hours=24)},
        )
    ).all()
    out.facts["count"] = len(rows)
    if rows:
        e = ctx.ev(
            "traps",
            OBSERVED,
            f"{len(rows)} traps recibidos en 24 h; el último: «{safety.clean(rows[0].message)[:120]}».",  # noqa: E501
            "alert_event",
            rows[0].time,
            href="/m/alerting/",
        )
        out.evidence.append(e)
    else:
        out.missing.append(
            "Sin traps recibidos de este nodo en 24 h (no prueba que no ocurrieran)."
        )
    return out


# --- topology, LLDP, impact, OSPF -------------------------------------------------------------


async def topology(ctx: Ctx, node: Node) -> Out:
    out = Out("topology")
    rows = (
        (
            await ctx.db.execute(
                select(LldpNeighbor)
                .where(LldpNeighbor.node_id == node.id)
                .order_by(LldpNeighbor.last_seen_at.desc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    active = [r for r in rows if r.state == "active"]
    out.facts.update(active=[], stale=len(rows) - len(active), descriptor=0)
    for r in active[:MAX_ROWS]:
        who = r.remote_sys_name or (
            str(r.remote_mgmt_ip) if r.remote_mgmt_ip else r.remote_chassis_id
        )
        out.facts["active"].append({"local_if": r.local_if, "remote": safety.clean(who or "?")})
    if active:
        newest = max(r.last_seen_at for r in active)
        out.evidence.append(
            ctx.ev(
                "topology",
                OBSERVED,
                f"{len(active)} vecinos LLDP activos (descubiertos por CLI)"
                + (f" y {len(rows) - len(active)} obsoletos." if len(rows) > len(active) else "."),
                "lldp_neighbor",
                newest,
                href="/m/topology/",
            )
        )
    else:
        out.missing.append(
            "Sin vecinos LLDP activos: la topología de este nodo no está confirmada."
        )
    inferred = (
        await ctx.db.execute(
            select(TopologyLink.id).where(TopologyLink.node_id == node.id).limit(50)
        )
    ).all()
    out.facts["descriptor"] = len(inferred)
    return out


async def route_impact(ctx: Ctx, node: Node) -> Out:
    """Impact of this node going down, from the active LLDP links (core.impact)."""
    out = Out("impact")
    adj, pe, all_nodes, nodes = await impact.load(ctx.db)
    result = impact.analyze(adj, node.id, pe, all_nodes=all_nodes)

    def names(ids: list[int]) -> list[str]:
        return [nodes[i].label for i in ids if i in nodes][:8]

    out.facts.update(
        isolated=names(result.isolated),
        isolated_n=len(result.isolated),
        degraded=names(result.degraded),
        degraded_n=len(result.degraded),
        has_links=result.node_has_links,
        anchor_kind=result.anchor_kind,
        unlinked=result.unlinked,
    )
    if not result.node_has_links:
        out.missing.append(
            "Sin enlaces LLDP activos hacia otros nodos de zt-nms: no se calcula el impacto."
        )
        return out
    out.evidence.append(
        ctx.ev(
            "impact",
            INFERRED,
            f"Si {node.label} cae: {len(result.isolated)} nodos perderían todo camino conocido "
            f"hasta {'un PE' if result.anchor_kind == 'pe' else 'el mayor grupo de la red'} y "
            f"{len(result.degraded)} vecinos conservarían otro camino. Solo cuenta enlaces LLDP; "
            f"{result.unlinked} nodos sin enlaces conocidos no pueden juzgarse.",
            "core.impact",
            None,
            age_s=None,
            href=f"/m/topology/impact/{node.id}",
        )
    )
    return out


async def ospf(ctx: Ctx, origin: str | None, target: str | None) -> Out:
    """Route and alternate route over a SAVED OSPF capture; never a query to a router."""
    from ztnms.modules.topology.ospf import Comparison, Snapshot, compare

    out = Out("ospf")
    row = await ctx.db.get(AppSetting, OSPF_SETTING)
    if row is None:
        out.missing.append(
            "No hay una captura OSPF guardada: no se puede evaluar la ruta alternativa."
        )
        return out
    try:
        snap = Snapshot.model_validate(row.value)
    except ValidationError:
        out.missing.append("La captura OSPF guardada no es válida y no se usa.")
        return out
    age = max(0, int((ctx.now - snap.observed_at).total_seconds()))
    out.facts.update(age_s=age, area=str(snap.area))
    if not origin or not target:
        out.evidence.append(
            ctx.ev(
                "ospf",
                OBSERVED,
                f"Captura OSPF del área {snap.area} con {len(snap.routers)} routers.",
                "app_setting",
                snap.observed_at,
            )
        )
        out.missing.append("Indique router de origen y destino para evaluar la ruta.")
        return out
    try:
        result = compare(
            Comparison.model_validate(
                {"snapshot": snap.model_dump(mode="json"), "origin": origin, "target": target}
            )
        )
    except ValidationError:
        out.missing.append("Origen y destino deben ser dos routers distintos de la captura.")
        return out
    out.facts.update(result)
    if result["cost"] is None:
        out.missing.append("En la captura no hay ruta entre esos routers.")
    paths, alt = len(result["routes"]), len(result["alternates"])
    if result["cost"] is not None:
        txt = f"Ruta {origin} → {target} de costo {result['cost']} ({paths} camino(s) de igual costo). "  # noqa: E501
        if result["failure"]:
            fail = result["failure"]
            txt += (
                f"Al excluir la adyacencia {fail['local']}→{fail['remote']} ({fail['interface']}) "
                + (
                    f"existe alternativa de costo {result['alternate_cost']}."
                    if alt
                    else "no queda ruta alternativa en la captura."
                )
            )
        out.evidence.append(
            ctx.ev(
                "ospf",
                INFERRED,
                txt + " Cálculo sobre captura guardada.",
                "ospf.snapshot",
                snap.observed_at,
            )
        )
    return out


# --- transport (external graph, read-only) --------------------------------------------------


async def transport(
    ctx: Ctx, node: Node, *, fetch: Callable[..., Awaitable[list[dict[str, Any]]]] | None = None
) -> Out:
    """The node in the external transport graph. When the graph does not answer, transport is
    «sin confirmar»: silence is never read as the absence of a route."""
    from ztnms.modules.datasources import transport as graph
    from ztnms.modules.datasources.client import SourceError

    out = Out("transport")
    out.facts["state"] = "unconfirmed"
    load = fetch or graph.node_views
    try:
        if ctx.settings is None:
            raise CryptoError("sin clave de cifrado")
        box = SecretBox(ctx.settings.secret_key)
        # its own savepoint: a rollback of the whole session would expire the node and every
        # row already read, and the answer would fail while using them
        async with ctx.db.begin_nested(), asyncio.timeout(TRANSPORT_TIMEOUT_S):
            views = await load(ctx.db, box, node)
    except (CryptoError, SourceError, TimeoutError, OSError):
        out.missing.append("Transporte sin confirmar: la fuente externa no respondió.")
        return out
    if not views:
        out.facts["state"] = "not_configured"
        out.missing.append("No hay una fuente de transporte activa: transporte sin confirmar.")
        return out
    for view in views:
        ans = view["node"]
        if not ans.usable:
            out.missing.append(
                safety.note(
                    f"Transporte sin confirmar: la fuente «{safety.quoted(view['source'].name)}» no respondió y no hay datos guardados.",  # noqa: E501
                    "Transporte sin confirmar: la fuente externa no respondió y no hay datos guardados.",  # noqa: E501
                )
            )
            continue
        data = ans.data or {}
        stale = ans.state == "stale"
        age = ans.age_s
        out.facts["state"] = "stale" if stale else "answered"
        out.facts["age_s"] = age
        if not data.get("found"):
            e = ctx.ev(
                "transport",
                IMPORTED,
                f"El grafo «{view['source'].name}» respondió sin registro de este nodo; no prueba que no haya transporte.",  # noqa: E501
                "datasource",
                None,
                age_s=age,
            )
        else:
            links, services, radios = (
                len(data.get(k) or []) for k in ("links", "services", "radios")
            )
            e = ctx.ev(
                "transport",
                IMPORTED,
                f"Grafo «{view['source'].name}»: {links} enlaces, {services} servicios y {radios} radios asociados"  # noqa: E501
                + (" (datos guardados; la fuente no respondió ahora)." if stale else "."),
                "datasource",
                None,
                age_s=age,
                href=f"/inventory/nodes/{node.id}",
            )
            out.facts.update(links=links, services=services, radios=radios)
        out.evidence.append(e)
        if stale:
            out.missing.append(
                "Transporte con datos antiguos: la fuente no respondió en esta consulta."
            )
    return out


# --- documents (RAG) ----------------------------------------------------------------------------


async def docs(ctx: Ctx, question: str) -> Out:
    out = Out("docs")
    hits, _ = await doc_search.search(ctx.db, question, doc_search.SearchFilter(), limit=3)
    out.facts.update(count=len(hits), flagged=0)
    for hit in hits:
        quote = safety.clean("".join(part for part, _ in hit.segments))
        flagged = safety.looks_like_instruction(quote)
        out.facts["flagged"] += int(flagged)
        out.evidence.append(
            ctx.ev(
                "docs",
                IMPORTED,
                quote if not flagged else f"[contiene instrucciones; se muestra sin usar] {quote}",
                f"{hit.title} · página {hit.page_no}",
                None,
                age_s=None,
                href=f"/documents/{hit.document_id}/pages/{hit.page_no}",
                suspicious=flagged,
            )
        )
    if not hits:
        out.missing.append(
            "La documentación incorporada no tiene páginas que respalden la consulta."
        )
    return out


# --- the closed table of tools ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Spec:
    name: str
    permission: str
    module: str | None  # the module that must be loaded, if any
    label: str


TOOLS: dict[str, Spec] = {
    s.name: s
    for s in (
        Spec("inventory", "core.inventory.view", None, "Inventario y capacidades"),
        Spec("availability", "core.inventory.view", None, "Disponibilidad y frescura"),
        Spec("collection", "core.inventory.view", None, "Estado de la recolección"),
        Spec("interfaces", "core.inventory.view", None, "Interfaces y muestras"),
        Spec("anomaly", "core.inventory.view", None, "Anomalía de una muestra"),
        Spec("alerts", "alerting.view", "alerting", "Alertas e incidentes"),
        Spec("traps", "alerting.view", "alerting", "Traps recibidos"),
        Spec("topology", "topology.view", "topology", "Topología y LLDP"),
        Spec("impact", "topology.view", "topology", "Impacto por enlaces LLDP"),
        Spec("ospf", "topology.view", "topology", "OSPF y ruta alternativa"),
        Spec("transport", "datasources.view", "datasources", "Transporte (grafo externo)"),
        Spec("console", "cli.run", "cli", "Diagnóstico en vivo (SNMP, CLI, consola SAFE)"),
        Spec("docs", "core.documents.view", None, "Documentación (RAG)"),
    )
}


def denial(ctx: Ctx, name: str) -> str | None:
    """Why a tool cannot run for this user and installation (None: it can)."""
    spec = TOOLS[name]
    if spec.module and spec.module not in ctx.modules:
        return f"{spec.label}: módulo «{spec.module}» desactivado."
    if not ctx.can(spec.permission):
        return f"{spec.label}: su rol no tiene permiso para esta fuente."
    return None


def _catalog_only() -> None:
    """Texts built as f-strings above that the catalog extractor cannot tell are Spanish."""
    translate_text("%(name)s: %(detail)s; sitio %(where)s; rol %(role)s.")
