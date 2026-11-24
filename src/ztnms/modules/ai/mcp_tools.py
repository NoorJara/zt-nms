"""The MCP tools of the assistant (ADR-081): bounded SQL, node status and topology.

All are read-only and run on data zt-nms already saved. ``sql_query`` is NOT free SQL: the model
picks one of a closed list of named queries and fills typed parameters; the statements are fixed
text here, run inside a rolled-back savepoint set to ``READ ONLY`` with a statement timeout.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, or_, select, text

from ztnms.core.models import CatalogItem, LldpNeighbor, Node, Site, TopologyLink
from ztnms.modules.ai import safety, tools
from ztnms.modules.ai.mcp import McpServer, McpTool
from ztnms.modules.ai.model import OBSERVED

MAX_CANDIDATES = 6
SQL_TIMEOUT_MS = 3000


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NodeArgs(_Args):
    node: str = Field(
        min_length=1,
        max_length=80,
        description="Nodo por id numérico, IP de gestión (IPv4) o nombre exacto.",
    )


class TopologyArgs(_Args):
    node: str | None = Field(
        default=None, min_length=1, max_length=80, description="Nodo (id, IP o nombre exacto)."
    )
    site: str | None = Field(
        default=None, min_length=1, max_length=60, description="Sitio por nemónico o nombre exacto."
    )

    @model_validator(mode="after")
    def _one(self) -> TopologyArgs:
        if (self.node is None) == (self.site is None):
            raise ValueError("indique exactamente uno: node o site")
        return self


class SqlArgs(_Args):
    query: Literal[
        "nodes_by_status",
        "active_alerts_by_severity",
        "nodes_in_site",
        "items_by_category",
        "stale_items",
    ] = Field(description="Consulta predefinida. No existe SQL libre.")
    site: str | None = Field(default=None, min_length=1, max_length=60)
    node_id: int | None = Field(default=None, ge=1, le=2147483647)
    limit: int = Field(default=20, ge=1, le=50)


# --- node resolution ----------------------------------------------------------------------------


async def resolve(ctx: tools.Ctx, ref: str) -> tuple[Node | None, str | None]:
    """The node a reference names, or why none (not found / ambiguous with candidates)."""
    ref = ref.strip()
    query = select(Node).where(Node.origin != "internal")
    if ref.isdigit() and len(ref) < 10:
        query = query.where(Node.id == int(ref))
    else:
        try:
            query = query.where(Node.mgmt_ip == str(ipaddress.IPv4Address(ref)))
        except ValueError:
            low = ref.lower()
            query = query.where(
                or_(func.lower(Node.sys_name) == low, func.lower(Node.display_name) == low)
            )
    rows = (await ctx.db.execute(query.order_by(Node.id).limit(MAX_CANDIDATES))).scalars().all()
    if not rows:
        return None, f"No existe un nodo identificado como «{safety.clean(ref)[:60]}»."
    if len(rows) > 1:
        names = "; ".join(f"id {n.id} {tools.node_name(n)}" for n in rows)
        return None, f"«{safety.clean(ref)[:60]}» nombra a más de un nodo: {names}. Use el id."
    return rows[0], None


def _merge(name: str, parts: dict[str, tools.Out]) -> tools.Out:
    out = tools.Out(name)
    for part_name, part in parts.items():
        out.evidence += part.evidence
        out.missing += part.missing
        out.facts[part_name] = part.facts
    return out


# --- node_status --------------------------------------------------------------------------------


async def node_status(ctx: tools.Ctx, args: NodeArgs) -> tools.Out:
    node, why = await resolve(ctx, args.node)
    if node is None:
        out = tools.Out("node_status")
        out.missing.append(why or "Nodo no encontrado.")
        return out
    parts: dict[str, tools.Out] = {}
    denied: list[str] = []
    for name in ("inventory", "availability", "collection", "alerts"):
        reason = tools.denial(ctx, name)
        if reason:
            denied.append(reason)
            continue
        parts[name] = await getattr(tools, name)(ctx, node)
    out = _merge("node_status", parts)
    out.missing += denied
    out.facts["node"] = {"id": node.id, "name": tools.node_name(node)}
    return out


# --- topology_neighbors -------------------------------------------------------------------------

MPLS_MISSING = (
    "Sin datos de vecindad MPLS/LDP resueltos en zt-nms: no se afirma ni se descarta ninguna "
    "adyacencia MPLS."
)


async def _node_neighbors(ctx: tools.Ctx, node: Node) -> tools.Out:
    out = await tools.topology(ctx, node)
    facts = out.facts.get("active") or []
    if facts:
        listing = "; ".join(f"{f['local_if']} ↔ {f['remote']}" for f in facts[:10])
        suspicious = safety.looks_like_instruction(listing)
        out.evidence.append(
            ctx.ev(
                "topology",
                OBSERVED,
                f"Vecinos LLDP activos de {tools.node_name(node)}: {listing}.",
                "lldp_neighbor",
                None,
                suspicious=suspicious,
                href="/m/topology/",
            )
        )
    mpls = (
        await ctx.db.execute(
            select(func.count())
            .select_from(CatalogItem)
            .where(CatalogItem.node_id == node.id, CatalogItem.category == "mpls")
        )
    ).scalar_one()
    out.facts["mpls_catalog_items"] = mpls
    out.missing.append(MPLS_MISSING)
    return out


async def topology_neighbors(ctx: tools.Ctx, args: TopologyArgs) -> tools.Out:
    if args.node is not None:
        node, why = await resolve(ctx, args.node)
        if node is None:
            out = tools.Out("topology_neighbors")
            out.missing.append(why or "Nodo no encontrado.")
            return out
        out = await _node_neighbors(ctx, node)
        out.tool = "topology_neighbors"
        return out
    out = tools.Out("topology_neighbors")
    site_ref = (args.site or "").strip().lower()
    site = (
        (
            await ctx.db.execute(
                select(Site).where(
                    or_(func.lower(Site.nemonico) == site_ref, func.lower(Site.name) == site_ref)
                )
            )
        )
        .scalars()
        .first()
    )
    if site is None:
        out.missing.append(f"No existe un sitio «{safety.clean(site_ref)[:60]}».")
        return out
    nodes = (
        (
            await ctx.db.execute(
                select(Node)
                .where(Node.site_id == site.id, Node.origin != "internal")
                .order_by(Node.id)
                .limit(30)
            )
        )
        .scalars()
        .all()
    )
    lines: list[str] = []
    for node in nodes:
        rows = (
            await ctx.db.execute(
                select(
                    LldpNeighbor.local_if,
                    LldpNeighbor.remote_sys_name,
                    LldpNeighbor.remote_chassis_id,
                )
                .where(LldpNeighbor.node_id == node.id, LldpNeighbor.state == "active")
                .limit(10)
            )
        ).all()
        links = (
            await ctx.db.execute(
                select(func.count())
                .select_from(TopologyLink)
                .where(TopologyLink.node_id == node.id)
            )
        ).scalar_one()
        who = "; ".join(f"{li} ↔ {safety.clean(rs or rc)[:60]}" for li, rs, rc in rows)
        lines.append(
            f"{tools.node_name(node)}: {len(rows)} vecinos LLDP activos"
            + (f" ({who})" if who else "")
            + (f"; {links} enlaces inferidos por descripción" if links else "")
        )
    if not nodes:
        out.missing.append(f"El sitio {site.nemonico or site.name} no tiene nodos monitoreados.")
    else:
        text_ = f"Sitio {site.nemonico or site.name}: " + " | ".join(lines)
        out.evidence.append(
            ctx.ev(
                "topology_neighbors",
                OBSERVED,
                text_,
                "lldp_neighbor",
                None,
                suspicious=safety.looks_like_instruction(text_),
                href="/m/topology/",
            )
        )
    out.facts["nodes"] = len(nodes)
    out.missing.append(MPLS_MISSING)
    return out


# --- sql_query (closed list of named queries) ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class Named:
    permission: str
    module: str | None
    sql: str
    params: tuple[str, ...]
    label: str


NAMED: dict[str, Named] = {
    "nodes_by_status": Named(
        "core.inventory.view",
        None,
        "SELECT mon_status AS estado, count(*) AS nodos FROM node "
        "WHERE origin <> 'internal' GROUP BY 1 ORDER BY 2 DESC LIMIT :limit",
        (),
        "Nodos por estado de disponibilidad",
    ),
    "active_alerts_by_severity": Named(
        "alerting.view",
        "alerting",
        "SELECT severity AS severidad, count(*) AS alertas FROM alert "
        "WHERE state = 'active' GROUP BY 1 ORDER BY 2 DESC LIMIT :limit",
        (),
        "Alertas activas por severidad",
    ),
    "nodes_in_site": Named(
        "core.inventory.view",
        None,
        "SELECT n.id, host(n.mgmt_ip) AS ip, coalesce(n.display_name, n.sys_name, '') AS nombre, "
        "n.mon_status AS estado FROM node n JOIN site s ON s.id = n.site_id "
        "WHERE n.origin <> 'internal' AND (lower(s.nemonico) = lower(:site) "
        "OR lower(s.name) = lower(:site)) ORDER BY n.id LIMIT :limit",
        ("site",),
        "Nodos de un sitio",
    ),
    "items_by_category": Named(
        "core.inventory.view",
        None,
        "SELECT c.category AS categoria, count(*) AS items, "
        "count(*) FILTER (WHERE m.enabled) AS activos "
        "FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id "
        "WHERE c.node_id = :node_id GROUP BY 1 ORDER BY 1 LIMIT :limit",
        ("node_id",),
        "Ítems monitoreados de un nodo por categoría",
    ),
    "stale_items": Named(
        "core.inventory.view",
        None,
        "SELECT c.category AS categoria, c.metric_key AS metrica, c.instance AS instancia, "
        "m.last_at AS ultima_muestra, m.interval_s AS intervalo_s "
        "FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id "
        "WHERE c.node_id = :node_id AND m.enabled AND "
        "(m.last_at IS NULL OR m.last_at < now() - make_interval(secs => m.interval_s * 3)) "
        "ORDER BY m.last_at NULLS FIRST LIMIT :limit",
        ("node_id",),
        "Ítems de un nodo sin muestra reciente (más de 3 intervalos)",
    ),
}


def _cell(value: Any) -> str:
    return safety.clean(str(value))[:80] if value is not None else "—"


async def sql_query(ctx: tools.Ctx, args: SqlArgs) -> tools.Out:
    out = tools.Out("sql_query")
    spec = NAMED[args.query]
    if (spec.module and spec.module not in ctx.modules) or not ctx.can(spec.permission):
        out.denied = f"{spec.label}: no permitido para este rol o instalación."
        out.missing.append(out.denied)
        return out
    bound: dict[str, Any] = {"limit": args.limit}
    for name in spec.params:
        value = getattr(args, name)
        if value is None:
            out.missing.append(f"La consulta «{args.query}» necesita el parámetro «{name}».")
            return out
        bound[name] = value
    savepoint = await ctx.db.begin_nested()
    try:
        await ctx.db.execute(text("SET LOCAL transaction_read_only = on"))
        await ctx.db.execute(text(f"SET LOCAL statement_timeout = {SQL_TIMEOUT_MS}"))
        result = await ctx.db.execute(text(spec.sql), bound)
        keys, rows = list(result.keys()), result.all()
    finally:
        await savepoint.rollback()  # restores the session: nothing of this stays set
    out.facts.update(query=args.query, columns=keys, rows=[[str(c) for c in r] for r in rows])
    if not rows:
        out.missing.append(f"La consulta «{args.query}» no devolvió filas.")
        return out
    body = "; ".join(
        ", ".join(f"{k}={_cell(v)}" for k, v in zip(keys, r, strict=True)) for r in rows
    )
    out.evidence.append(
        ctx.ev(
            "sql_query",
            OBSERVED,
            f"{spec.label}: {body}.",
            f"consulta predefinida {args.query}",
            None,  # a snapshot of saved rows: their own freshness is not claimed
            suspicious=safety.looks_like_instruction(body),
        )
    )
    return out


MCP_TOOLS: dict[str, McpTool] = {
    t.name: t
    for t in (
        McpTool(
            "node_status",
            "Estado de un nodo: catálogo y capacidades, disponibilidad, última recolección y "
            "alertas activas. Solo lectura sobre datos guardados.",
            NodeArgs,
            node_status,
            "core.inventory.view",
        ),
        McpTool(
            "topology_neighbors",
            "Vecinos LLDP (y enlaces inferidos) de un nodo o de un sitio. Informa explícitamente "
            "que no hay datos de vecindad MPLS.",
            TopologyArgs,
            topology_neighbors,
            "topology.view",
            "topology",
        ),
        McpTool(
            "sql_query",
            "Consulta de solo lectura predefinida (no SQL libre): "
            + ", ".join(f"{k} ({v.label})" for k, v in NAMED.items())
            + ".",
            SqlArgs,
            sql_query,
            "core.inventory.view",
        ),
    )
}
SERVER = McpServer(MCP_TOOLS)
