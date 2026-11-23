"""The reasoning engine of the operational assistant (M15), separate from any provider.

``ask`` gathers evidence with the closed set of read-only tools and hands it to a *provider* that
writes the report. The default provider is a deterministic rule set (no model, no network). A local
model or another service can be added by implementing :class:`Provider`; whatever it returns goes
through :func:`model.verify`, so it cannot cite evidence that does not exist or turn a guess into
a confirmed fact.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from ztnms.core.models import Node
from ztnms.modules.ai import tools
from ztnms.modules.ai.model import (
    CONFIRMED,
    IMPORTED,
    INDETERMINATE,
    INFERRED,
    INSUFFICIENT,
    OBSERVED,
    PROBABLE,
    UNKNOWN,
    Check,
    Claim,
    Evidence,
    Report,
    verify,
)

TransportFetch = Callable[..., Awaitable[list[dict[str, Any]]]]


@dataclass(frozen=True, slots=True)
class Scope:
    node_id: int | None = None
    item_id: int | None = None
    question: str = ""
    ospf_origin: str | None = None
    ospf_target: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "item_id": self.item_id,
            "ospf": bool(self.ospf_origin and self.ospf_target),
        }


class Provider(Protocol):
    """Writes a report from gathered evidence. It receives data only: no database, no tools."""

    name: str

    def compose(self, scope: Scope, node: Node | None, outs: dict[str, tools.Out]) -> Report: ...


def _refs(out: tools.Out | None) -> tuple[str, ...]:
    return tuple(e.id for e in out.evidence) if out else ()


class RuleProvider:
    """Deterministic provider: fixed rules, every sentence tied to evidence ids."""

    name = "rules"

    def compose(self, scope: Scope, node: Node | None, outs: dict[str, tools.Out]) -> Report:
        rep = Report(scope=scope.public(), summary="")
        for out in outs.values():
            rep.evidence.extend(out.evidence)
            rep.missing.extend(out.missing)
        claims = rep.claims
        get = outs.get
        if node is not None:
            self._node(node, outs, claims, rep)
        if (an := get("anomaly")) is not None and an.evidence:
            state = an.facts.get("state")
            claims.append(
                Claim(
                    an.evidence[0].text
                    + (
                        " Es una desviación para revisar, no una avería probada."
                        if state == "departure"
                        else ""
                    ),
                    OBSERVED,
                    PROBABLE if state == "departure" else CONFIRMED,
                    _refs(an),
                )
            )
        if (d := get("docs")) is not None:
            usable = [e for e in d.evidence if not e.suspicious]
            for e in usable:
                claims.append(
                    Claim(
                        f"Documentación ({e.source}): «{e.text}». Describe el producto o el procedimiento; "  # noqa: E501
                        "no verifica el estado actual de la red.",
                        IMPORTED,
                        INDETERMINATE,
                        (e.id,),
                    )
                )
            if d.facts.get("flagged"):
                rep.missing.append(
                    f"{d.facts['flagged']} extracto(s) de documentos contienen instrucciones: se "
                    "muestran como texto inerte y no se usan como evidencia."
                )
            if len({e.source.split(" · ")[0] for e in usable}) > 1:
                rep.missing.append(
                    "Hay varias fuentes documentales: no se reconcilian automáticamente; compare las citas."  # noqa: E501
                )
        self._finish(scope, node, rep)
        return rep

    # --- node scope ---------------------------------------------------------------------------

    def _node(
        self, node: Node, outs: dict[str, tools.Out], claims: list[Claim], rep: Report
    ) -> None:
        av, col = outs.get("availability"), outs.get("collection")
        ifs, al = outs.get("interfaces"), outs.get("alerts")
        status = av.facts.get("status") if av else None
        node_down = status == "down"
        name = tools.node_name(node)
        if av and av.evidence:
            e = av.evidence[0]
            if status == "down":
                claims.append(
                    Claim(
                        f"{name} no responde al chequeo ({age_phrase(e)}).",
                        OBSERVED,
                        CONFIRMED,
                        (e.id,),
                    )
                )
            elif status == "up":
                claims.append(
                    Claim(
                        f"{name} responde al chequeo de alcanzabilidad ({age_phrase(e)}).",
                        OBSERVED,
                        CONFIRMED,
                        (e.id,),
                    )
                )
            else:
                claims.append(
                    Claim(
                        f"{name}: el chequeo indica «{status}» ({age_phrase(e)}).",
                        OBSERVED,
                        PROBABLE,
                        (e.id,),
                    )
                )
        else:
            claims.append(
                Claim(f"No hay un chequeo de disponibilidad de {name}.", UNKNOWN, INSUFFICIENT)
            )
        if col and col.evidence and status == "up" and (col.facts["errors"] or col.facts["stale"]):
            claims.append(
                Claim(
                    f"Recolección degradada con el nodo accesible: {col.facts['errors']} ítems con error y "  # noqa: E501
                    f"{col.facts['stale']} sin muestra reciente de {col.facts['total']}. Esto no indica que el equipo esté caído.",  # noqa: E501
                    OBSERVED,
                    CONFIRMED,
                    _refs(col),
                )
            )
        elif col and col.evidence and node_down:
            claims.append(
                Claim(
                    "Las muestras de un nodo que no responde no permiten distinguir qué componente falló.",  # noqa: E501
                    INFERRED,
                    PROBABLE,
                    _refs(col) + _refs(av),
                )
            )
        if ifs and ifs.facts.get("down"):
            for d in ifs.facts["down"]:
                tail = (
                    " El nodo sigue accesible: no se declara caído."
                    if status == "up"
                    else " El nodo no responde: la lectura puede ser anterior a la caída."
                    if node_down
                    else " Sin chequeo reciente del nodo."
                )
                claims.append(
                    Claim(
                        f"Interfaz {d['name']} en estado {d['state']}.{tail}",
                        OBSERVED,
                        CONFIRMED,
                        (d["ref"],),
                    )
                )
            extra = ifs.facts["down_total"] - len(ifs.facts["down"])
            if extra > 0:
                claims.append(
                    Claim(
                        f"Otras {extra} interfaces también caídas (lista acotada).",
                        OBSERVED,
                        PROBABLE,
                        _refs(ifs),
                    )
                )
        if al:
            for e in al.evidence:
                claims.append(Claim(e.text, OBSERVED, CONFIRMED, (e.id,)))
        if (tr := outs.get("traps")) and tr.evidence:
            claims.append(Claim(tr.evidence[0].text, OBSERVED, CONFIRMED, (tr.evidence[0].id,)))
        self._impact(node, outs, claims, status, ifs)

    def _impact(
        self,
        node: Node,
        outs: dict[str, tools.Out],
        claims: list[Claim],
        status: Any,
        ifs: tools.Out | None,
    ) -> None:
        inv = outs.get("inventory")
        if inv and inv.facts.get("site_total"):
            c = inv.facts["site_counts"]
            claims.append(
                Claim(
                    f"Sitio {inv.facts['site']}: {c.get('up', 0)} de {inv.facts['site_total']} nodos responden, "  # noqa: E501
                    f"{c.get('down', 0)} sin respuesta, {c.get('warning', 0)} con aviso y {c.get('unmonitored', 0)} sin monitoreo.",  # noqa: E501
                    OBSERVED,
                    PROBABLE,
                    _refs(inv),
                    "impact",
                )
            )
        topo, imp = outs.get("topology"), outs.get("impact")
        down_ifs = {d["name"] for d in (ifs.facts.get("down", []) if ifs else [])}
        if topo and topo.facts.get("active") and down_ifs:
            hit = [n for n in topo.facts["active"] if n["local_if"] in down_ifs]
            if hit:
                who = ", ".join(sorted({n["remote"] for n in hit}))[:160]
                claims.append(
                    Claim(
                        f"La interfaz caída conecta según LLDP con: {who}. Ese enlace se considera sin servicio; "  # noqa: E501
                        f"otros {len(topo.facts['active']) - len(hit)} vecinos activos no se ven afectados por esta interfaz.",  # noqa: E501
                        INFERRED,
                        PROBABLE,
                        _refs(topo),
                        "impact",
                    )
                )
        if imp and imp.evidence and status == "down":
            claims.append(Claim(imp.evidence[0].text, INFERRED, PROBABLE, _refs(imp), "impact"))
        elif imp and imp.evidence:
            claims.append(
                Claim(
                    "El nodo responde: el impacto por caída del nodo es hipotético y no se declara. "  # noqa: E501
                    + imp.evidence[0].text,
                    INFERRED,
                    INDETERMINATE,
                    _refs(imp),
                    "impact",
                )
            )
        if (osp := outs.get("ospf")) and osp.evidence:
            e = osp.evidence[-1]
            claims.append(
                Claim(
                    e.text,
                    INFERRED,
                    PROBABLE if e.age_s is not None and e.age_s < 86400 else INDETERMINATE,
                    (e.id,),
                    "impact",
                )
            )
        tp = outs.get("transport")
        if tp is None:  # module off or no permission: the transport layer was not consulted
            claims.append(
                Claim(
                    "Transporte sin confirmar: no se consultó la capa de transporte; no se "
                    "interpreta como ausencia de ruta ni de dependencias.",
                    UNKNOWN,
                    INSUFFICIENT,
                    (),
                    "impact",
                )
            )
        else:
            if tp.evidence:
                stale = tp.facts.get("state") == "stale"
                claims.append(
                    Claim(
                        tp.evidence[0].text,
                        IMPORTED,
                        INDETERMINATE if stale else PROBABLE,
                        _refs(tp),
                        "impact",
                    )
                )
            else:
                claims.append(
                    Claim(
                        "Transporte sin confirmar: no se interpreta como ausencia de ruta ni de dependencias.",  # noqa: E501
                        UNKNOWN,
                        INSUFFICIENT,
                        (),
                        "impact",
                    )
                )

    # --- summary and checks -------------------------------------------------------------------

    def _finish(self, scope: Scope, node: Node | None, rep: Report) -> None:
        known = [c for c in rep.claims if c.kind != UNKNOWN and c.section == "what"]
        if not known:
            rep.summary = (
                "Datos insuficientes: las fuentes consultadas no aportan evidencia para "
                "responder. No se afirma ningún estado."
            )
        else:
            rep.summary = (
                known[0].text
                if node is not None
                else "Referencias documentales encontradas; no describen el estado actual."
            )
            if node is not None and len(known) > 1:
                rep.summary += f" Además, {len(known) - 1} hallazgo(s) con evidencia."
        if node is not None:
            n = node.id
            rep.checks += [
                Check("Revisar los datos recientes del nodo", f"/inventory/nodes/{n}/data"),
                Check("Revisar las alertas abiertas", "/m/alerting/"),
                Check("Comparar con la topología LLDP", "/m/topology/"),
            ]
            if any(m.startswith("Sin vecinos LLDP") for m in rep.missing):
                rep.checks.append(
                    Check("Actualizar LLDP por CLI de solo lectura desde Topología", "/m/topology/")
                )
            if any("OSPF" in m for m in rep.missing):
                rep.checks.append(
                    Check("Evaluar OSPF con una captura guardada", "/m/topology/ospf")
                )
            if any("Transporte" in m or "transporte" in m for m in rep.missing):
                rep.checks.append(
                    Check("Comprobar el estado de la fuente de transporte", "/m/datasources/")
                )
        if any(e.tool == "docs" for e in rep.evidence):
            rep.checks.append(
                Check("Abrir la página citada y contrastarla con el equipo", "/documents")
            )


def age_phrase(e: Evidence) -> str:
    return tools.age_text(e.age_s)


PROVIDERS: dict[str, Provider] = {"rules": RuleProvider()}


async def ask(
    ctx: tools.Ctx,
    scope: Scope,
    *,
    provider: str = "rules",
    transport_fetch: TransportFetch | None = None,
) -> tuple[Report, list[str]]:
    """Run the tools the scope and the user's permissions allow, compose and verify the report.

    Returns the report and the tool names that actually ran."""
    node = await ctx.db.get(Node, scope.node_id) if scope.node_id else None
    if node is not None and node.origin == "internal":
        node = None
    wanted: list[str] = []
    if node is not None:
        wanted += [
            "inventory",
            "availability",
            "collection",
            "interfaces",
            "alerts",
            "traps",
            "topology",
            "impact",
            "transport",
        ]
        if scope.ospf_origin and scope.ospf_target:
            wanted.append("ospf")
    if scope.item_id:
        wanted.append("anomaly")
    if scope.question.strip():
        wanted.append("docs")
    outs: dict[str, tools.Out] = {}
    denied: list[str] = []
    for name in wanted:
        reason = tools.denial(ctx, name)
        if reason:
            denied.append(reason)
            continue
        if name == "anomaly":
            outs[name] = await tools.anomaly(ctx, scope.item_id or 0)
        elif name == "docs":
            outs[name] = await tools.docs(ctx, scope.question.strip())
        elif name == "ospf":
            outs[name] = await tools.ospf(ctx, scope.ospf_origin, scope.ospf_target)
        elif node is None:
            continue
        elif name == "transport":
            outs[name] = await tools.transport(ctx, node, fetch=transport_fetch)
        else:
            outs[name] = await getattr(tools, {"impact": "route_impact"}.get(name, name))(ctx, node)
    report = PROVIDERS[provider].compose(scope, node, outs)
    report.provider = provider
    report.tools = list(outs)
    report.denied = denied
    report.missing = list(dict.fromkeys([*denied, *report.missing]))
    return verify(report), list(outs)
