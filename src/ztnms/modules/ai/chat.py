"""«Ask the AI about your network»: the home page's general question over the assistant.

It adds no data source and no new power: it chooses the scope (whole network, one site or one
failure), asks for a device, an interface or an OSPF destination only when the question needs it,
and answers with the same read-only tools, evidence rules and model agent as the assistant. Without
a model the answer is a rule-based picture of the scope: it does not interpret free text, and says
so. Nothing here runs on a page refresh: only an explicit question reaches this module.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text

from ztnms.core import alert_query
from ztnms.core.alert_query import AlertFilter
from ztnms.core.models import Alert, CatalogItem, MonitoredItem, Node, NodeComponent, Site
from ztnms.modules.ai import (
    agent,
    alerts_view,
    analysis,
    briefing,
    destination,
    diagnosis,
    engine,
    live,
    reach,
    safety,
    tools,
)
from ztnms.modules.ai.inference import Backend, InferenceError
from ztnms.modules.ai.intent import Intent, Previous, interpret
from ztnms.modules.ai.model import (
    IMPORTED,
    INDETERMINATE,
    INSUFFICIENT,
    OBSERVED,
    PROBABLE,
    UNKNOWN,
    Claim,
    Report,
    verify,
)
from ztnms.modules.alerting import condition, trap_view

MAX_OPTIONS = 200
MAX_DOWN = 8
_OSPF = re.compile(r"\bospf\b|\b(ruta|camino)\b.{0,40}\b(hacia|hasta|entre|desde|destino)\b", re.I)
_OSPF_ROUTE = re.compile(r"\b(ruta|camino)\b.{0,40}\b(hacia|hasta|entre|desde|destino)\b", re.I)
_THAT_DEVICE = re.compile(
    r"\b(este|ese|el|del|al)\s+(equipo|nodo|router|switch)\b(?!\s+de\s+red)", re.I
)
_THAT_PORT = re.compile(
    r"\b(esta|esa|la|de la)\s+(interfaz|interface)\b|\b(este|ese)\s+puerto\b", re.I
)
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")


class ChatAsk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=2, max_length=300)
    alert_id: int | None = Field(default=None, ge=1, le=2147483647)
    site_id: int | None = Field(default=None, ge=1, le=2147483647)
    node_id: int | None = Field(default=None, ge=1, le=2147483647)
    interface: str | None = Field(default=None, max_length=255)
    ospf_origin: str | None = Field(default=None, max_length=15)
    ospf_target: str | None = Field(default=None, max_length=15)
    mode: Literal["rules", "agent"] = "rules"
    previous: Previous | None = None  # the filter of the last answer: follow-ups change it


class NotAllowedError(RuntimeError):
    """The chosen scope needs a permission this user lacks."""


class NotFoundError(RuntimeError):
    """The chosen failure, site or node does not exist."""


@dataclass(slots=True)
class Choice:
    label: str
    alert: Alert | None = None
    site: Site | None = None
    node: Node | None = None
    interface: str | None = None
    ospf: tuple[str, str] | None = None
    intent: Intent | None = None  # set when the question is about alarms or traps
    history: bool = False  # «¿se intentó por consola?»: stored evidence only
    conflict: dict[str, object] | None = None  # the words name another device: nothing runs
    # a live diagnosis was asked for: what the page offers to confirm. Text never connects (ADR-105)
    proposal: dict[str, object] | None = None
    # a history question about several devices or alarms: (device, alarm) of each
    targets: list[tuple[Node | None, Alert | None]] = field(default_factory=list)
    unrun: bool = False  # talks about diagnosis or CPU without being a request to connect


def _address(text: str | None) -> str | None:
    try:
        return str(ipaddress.IPv4Address((text or "").strip()))
    except ValueError:
        return None


async def _inventory(ctx: tools.Ctx, site_id: int | None) -> list[Node]:
    if not ctx.can("core.inventory.view"):
        return []
    stmt = select(Node).where(Node.origin != "internal").order_by(Node.id)
    if site_id:
        stmt = stmt.where(Node.site_id == site_id)
    return list((await ctx.db.execute(stmt.limit(5000))).scalars())


def _mentioned(question: str, nodes: list[Node]) -> list[Node]:
    """Nodes whose management IP or full name appears in the question."""
    text = question.casefold()
    addresses = set(_IPV4.findall(question))
    hits = []
    for n in nodes:
        name = (n.shown_name or "").casefold()
        named = len(name) > 2 and re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text)
        if named or str(n.mgmt_ip) in addresses:
            hits.append(n)
    return hits


def _device(node: Node) -> dict[str, object]:
    return {"id": node.id, "name": node.shown_name or "nombre pendiente", "ip": str(node.mgmt_ip)}


async def _history_scope(
    ctx: tools.Ctx, choice: Choice, question: str, nodes: list[Node]
) -> tuple[list[Node], list[str], str]:
    """Point a history question at the episodes it asks about.

    Each coordinated part («… o en A») must refer to ONE device; those episodes replace the
    selection (reading only). Otherwise returns (devices, unknown words, why it is unclear) and the
    selection stays as it was."""
    refs, named, unknown = destination.history_words(question, nodes)
    if unknown or destination.shared_name(question, named):
        return named, unknown, ""
    if refs and tools.denial(ctx, "alerts"):
        raise NotAllowedError("Su rol o la instalación no permiten consultar alertas.")
    alerts: dict[int, Alert] = {}
    for ref in refs:
        found = await ctx.db.get(Alert, ref) if ref < 2**31 else None
        if found is None:
            return named, [f"alarma #{ref}"], ""
        alerts[ref] = found
    selected_node, selected_alert = choice.node, choice.alert
    by_id = {n.id: n for n in nodes}

    def called(node_id: int | None) -> str:
        node = by_id.get(node_id or 0)
        return tools.node_name(node) if node else "otro equipo"

    pairs: list[tuple[Node | None, Alert | None]] = []
    for part in destination.history_parts(question, named):
        episodes = [alerts[n] for n in part.alarms]
        devices = list(part.devices)
        if part.this_episode and selected_alert is not None:
            episodes.append(selected_alert)
        elif part.this_episode or part.this_device:
            if selected_node is None:
                return named, [], "No hay un episodio o equipo seleccionado al que referirse."
            devices.append(selected_node.id)
        owners = {a.node_id for a in episodes} | set(devices)
        if len({a.id for a in episodes}) > 1 or len(owners) > 1:
            words = [f"la alarma #{a.id} es de {safety.clean(called(a.node_id))}" for a in episodes]
            words += [f"se nombra {safety.clean(called(d))}" for d in dict.fromkeys(devices)]
            return named, [], f"Las referencias no coinciden: {'; '.join(words)}."
        if episodes:
            node = await ctx.db.get(Node, episodes[0].node_id) if episodes[0].node_id else None
            visible = (
                node is not None and node.origin != "internal" and ctx.can("core.inventory.view")
            )
            pairs.append((node if visible else None, episodes[0]))
        else:
            pairs.append((by_id[devices[0]], None))
    # the same episode or device written twice is one answer
    covered = {a.node_id for _, a in pairs if a is not None}
    unique: dict[tuple[str, int], tuple[Node | None, Alert | None]] = {}
    for node, alert in pairs:
        if alert is not None:
            unique[("alarm", alert.id)] = (node, alert)
        elif node is not None and node.id not in covered:
            unique[("node", node.id)] = (node, None)
    pairs = list(unique.values())
    if len(pairs) > 5:
        return named, [], "Se pueden consultar hasta cinco episodios o equipos por pregunta."
    if len(pairs) > 1:
        choice.targets, choice.alert, choice.node = pairs, None, None
        words = [
            f"Alerta #{a.id}" if a else f"Equipo {n.shown_name or n.mgmt_ip}" if n else ""
            for n, a in pairs
        ]
        choice.label = " y ".join(w for w in words if w)
    elif pairs and pairs[0][1] is not None:
        choice.node, choice.alert = pairs[0]
        choice.label = await alert_label(ctx, pairs[0][1])
    elif pairs:
        only = pairs[0][0]
        assert only is not None  # noqa: S101 - a pair has a device or an alarm
        if choice.node is None or choice.alert is None or only.id != choice.node.id:
            choice.alert, choice.node = None, only
            choice.label = "Toda la red"  # the label below names the device
    return [], [], ""


async def _interfaces(ctx: tools.Ctx, node_id: int) -> list[str]:
    rows = await ctx.db.execute(
        select(NodeComponent.key)
        .where(
            NodeComponent.node_id == node_id,
            NodeComponent.kind == "interface",
            NodeComponent.valid_to.is_(None),
        )
        .order_by(NodeComponent.key)
        .limit(MAX_OPTIONS)
    )
    return [str(k) for k in rows.scalars()]


def _node_field(nodes: list[Node], why: str) -> dict[str, object]:
    return {
        "field": "node_id",
        "label": "Equipo",
        "why": why,
        "options": [
            {"value": n.id, "label": f"{n.shown_name or 'nombre pendiente'} · {n.mgmt_ip}"}
            for n in nodes[:MAX_OPTIONS]
        ],
    }


async def alert_label(ctx: tools.Ctx, alert: Alert) -> str:
    """«Alerta #59 · Sesión BGP caída · TXL03»: the context shown above the question."""
    node = await ctx.db.get(Node, alert.node_id) if alert.node_id else None
    site_id = node.site_id if node is not None else alert.detail.get("site_id")
    site = await ctx.db.get(Site, int(site_id)) if site_id else None
    parts = [f"Alerta #{alert.id}", safety.clean(alert.title.split(" — ")[0])[:80]]
    if site is not None:
        parts.append(site.nemonico or site.name)
    return " · ".join(parts)


async def choose(ctx: tools.Ctx, ask: ChatAsk) -> tuple[Choice, list[dict[str, object]]]:
    """The scope of the question and what is still needed to answer it (usually nothing)."""
    choice = Choice(label="Toda la red")
    if ask.alert_id:
        if tools.denial(ctx, "alerts"):
            raise NotAllowedError("Su rol o la instalación no permiten consultar alertas.")
        choice.alert = await ctx.db.get(Alert, ask.alert_id)
        if choice.alert is None:
            raise NotFoundError("La falla seleccionada ya no existe.")
        choice.label = await alert_label(ctx, choice.alert)
    elif ask.site_id:
        choice.site = await ctx.db.get(Site, ask.site_id)
        if choice.site is None:
            raise NotFoundError("El sitio filtrado ya no existe.")
        choice.label = f"Sitio {choice.site.name}"

    families = alert_query.catalogue(await alert_query.trap_types(ctx.db))
    places = [(s.id, s.name, s.nemonico) for s in (await ctx.db.execute(select(Site))).scalars()]
    intent = interpret(ask.question, families=families, sites=places, previous=ask.previous)
    if intent.alarms and not _OSPF_ROUTE.search(ask.question):
        choice.intent = intent
        if choice.alert is None:
            if intent.site_id:
                choice.site = await ctx.db.get(Site, intent.site_id)
            elif intent.whole_network:
                choice.site = None
            choice.label = f"Sitio {choice.site.name}" if choice.site else "Toda la red"

    scoped = await _inventory(ctx, choice.site.id if choice.site else None)
    needs: list[dict[str, object]] = []
    wanted = ask.node_id or (choice.alert.node_id if choice.alert else None)
    if wanted and ctx.can("core.inventory.view"):
        node = await ctx.db.get(Node, wanted)
        if node is not None and node.origin != "internal":
            choice.node = node
        elif ask.node_id:
            raise NotFoundError("El equipo elegido ya no existe.")
    inherits = not destination.history_asked(ask.question) and (
        destination.parse_request(ask.question) is None
    )
    if (
        inherits
        and choice.node is None
        and choice.alert is None
        and choice.intent
        and intent.node_id
    ):
        # the follow-up keeps its device; ``previous`` comes from the page: check it like any id
        node = await ctx.db.get(Node, intent.node_id) if ctx.can("core.inventory.view") else None
        if node is not None and node.origin != "internal":
            choice.node = node
    # What the operator had selected is settled before reading names. Writing never connects: a
    # recognized request only yields the proposal whose button runs on one device id.
    selected = choice.node
    choice.history = destination.history_asked(ask.question)
    parsed = None if choice.history else destination.parse_request(ask.question)
    loose = None if choice.history or parsed else live.goal_of(ask.question)
    if choice.history or parsed:
        choice.intent = None  # not a follow-up of the last alarm filter
    context = selected is not None or choice.alert is not None
    others: list[Node] = []
    unknown: list[str] = []
    why = ""
    everyone = await _inventory(ctx, None) if choice.history or parsed or loose else []
    if choice.history:
        others, unknown, why = await _history_scope(ctx, choice, ask.question, everyone)
        selected = selected if others or unknown or why else choice.node
    elif parsed:
        goal, slot = parsed
        spoken = destination.candidates(slot, everyone)
        offered = list(spoken)
        if selected is not None and destination.generic(slot):
            offered.insert(0, selected)
        # a device named like any word of the request is a candidate too: the operator picks
        offered += destination.written(ask.question, everyone)
        offered = list({n.id: n for n in offered}.values())
        unknown = [] if spoken or destination.generic(slot) else [slot]
        if not offered and unknown:
            offered = destination.mentioned(slot, None, everyone)
        if spoken or unknown or context:  # with nothing named or selected: pick one
            if choice.alert is None and selected is not None:
                choice.label = f"Equipo {selected.shown_name or selected.mgmt_ip}"
            choice.proposal = {
                "goal": goal,
                "selected": _device(selected) if selected else None,
                "selected_context": choice.label if choice.alert is not None else None,
                "candidates": [_device(n) for n in offered[:8]],
                "unknown": [safety.clean(safety.redact(w))[:60] for w in unknown],
                "denied": tools.denial(ctx, "console"),
            }
            return choice, []
        if ctx.can("core.inventory.view"):
            return choice, [_node_field(everyone, "Elija el equipo antes de diagnosticar.")]
    elif loose and context:
        others = destination.mentioned(ask.question, selected, everyone)
    if others or unknown or why:
        choice.conflict = {
            "why": why,
            "kind": "history" if choice.history else "read",
            "selected": _device(selected) if selected else None,
            "selected_context": choice.label if choice.alert is not None else None,
            "requested": [_device(n) for n in others[:5]],
            "unknown": [safety.clean(safety.redact(w))[:60] for w in unknown],
        }
        if choice.alert is None and selected is not None:
            choice.label = f"Equipo {selected.shown_name or selected.mgmt_ip}"
        return choice, []
    choice.unrun = loose is not None
    if choice.node is None and choice.alert is None and not choice.targets:
        hits = _mentioned(ask.question, scoped)
        if len(hits) == 1:
            choice.node = hits[0]
        elif len(hits) > 1 and (_THAT_PORT.search(ask.question) or len(hits) > 2):
            needs.append(_node_field(hits, "La pregunta nombra varios equipos."))

    if choice.intent is None and _OSPF.search(ask.question):
        found = [a for a in map(_address, _IPV4.findall(ask.question)) if a]
        origin = _address(ask.ospf_origin) or (found[0] if len(found) > 1 else None)
        target = _address(ask.ospf_target) or (found[1] if len(found) > 1 else None)
        if origin and target:
            choice.ospf = (origin, target)
        elif not tools.denial(ctx, "ospf"):
            needs.append(
                {
                    "field": "ospf",
                    "label": "Routers OSPF de origen y destino (IPv4)",
                    "why": "La ruta se calcula entre dos routers de la captura OSPF guardada.",
                }
            )
    device = _THAT_DEVICE.search(ask.question)
    port = _THAT_PORT.search(ask.question)
    if choice.intent is not None:  # alarms of the network need no device unless one is meant
        port = None
    if (
        (device or port or (choice.history and choice.alert is None))
        and choice.node is None
        and not choice.targets
        and not needs
        and ctx.can("core.inventory.view")
    ):
        needs.append(
            _node_field(scoped, "La pregunta se refiere a un equipo que no está indicado.")
        )
    if port and choice.node is not None:
        names = await _interfaces(ctx, choice.node.id)
        lowered = ask.question.casefold()
        choice.interface = ask.interface if ask.interface in names else None
        if choice.interface is None:
            named = [n for n in names if n.casefold() in lowered]
            choice.interface = max(named, key=len) if named else None
        if choice.interface is None and names:
            needs.append(
                {
                    "field": "interface",
                    "label": "Interfaz",
                    "why": f"¿Cuál interfaz de {choice.node.shown_name or choice.node.mgmt_ip}?",
                    "options": [{"value": n, "label": n} for n in names],
                }
            )
    if choice.node is not None and choice.alert is None:
        shown = f"equipo {choice.node.shown_name or choice.node.mgmt_ip}"
        choice.label = (
            f"Equipo {choice.node.shown_name or choice.node.mgmt_ip}"
            if choice.label == "Toda la red"
            else f"{choice.label} · {shown}"
        )
    if choice.interface:
        choice.label += f" · interfaz {choice.interface}"
    return choice, needs


# --- rule-based answers ----------------------------------------------------------------------


async def _down_interfaces(ctx: tools.Ctx, report: Report, site_id: int | None) -> None:
    if not ctx.can("core.inventory.view"):
        return
    stmt = (
        select(Node, NodeComponent.key, MonitoredItem.last_text, MonitoredItem.last_at)
        .join(CatalogItem, CatalogItem.node_id == Node.id)
        .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .join(NodeComponent, NodeComponent.id == CatalogItem.component_id)
        .where(
            Node.origin != "internal",
            CatalogItem.metric_key == "if.oper_status",
            CatalogItem.gone_at.is_(None),
            MonitoredItem.enabled,
            MonitoredItem.last_text.is_not(None),
            MonitoredItem.last_text != "up",
        )
        .order_by(MonitoredItem.last_at.desc())
        .limit(MAX_DOWN)
    )
    if site_id:
        stmt = stmt.where(Node.site_id == site_id)
    for node, key, state, at in (await ctx.db.execute(stmt)).all():
        text = (
            f"{tools.node_name(node)}: interfaz {safety.clean(key)} en estado {state} "
            "(última lectura guardada)."
        )
        e = ctx.ev(
            "interfaces", OBSERVED, text, "monitored_item.last_text", at,
            href=f"/inventory/nodes/{node.id}/data",
        )  # fmt: skip
        report.evidence.append(e)
        report.claims.append(Claim(text, OBSERVED, PROBABLE, (e.id,)))


async def _documents(ctx: tools.Ctx, report: Report, question: str) -> None:
    reason = tools.denial(ctx, "docs")
    if reason:
        report.missing.append(reason)
        return
    out = await tools.docs(ctx, safety.clean(question))
    report.scope["docs_searched"] = True
    report.evidence.extend(out.evidence)
    report.missing.extend(out.missing)
    for e in out.evidence:
        if not e.suspicious:
            report.claims.append(
                Claim(
                    f"Documentación ({e.source}): «{e.text}». No verifica el estado de la red.",
                    IMPORTED,
                    INDETERMINATE,
                    (e.id,),
                )
            )


def _alert_claim(ctx: tools.Ctx, report: Report, alert: Alert) -> None:
    states = alerts_view.STATE_ES
    who = alert.resolved_by if alert.state == "resolved" else alert.acked_by
    text = (
        f"Alerta seleccionada #{alert.id}: «{safety.clean(alert.title)}», severidad "
        f"{alerts_view.SEVERITY_ES.get(alert.severity, alert.severity)}, "
        f"{states.get(alert.state, alert.state)}"
        f"{f' por {who}' if who and who != 'auto' else ''}, abierta el "
        f"{alert.opened_at:%Y-%m-%d %H:%M} UTC."
    )
    e = ctx.ev(
        "alerts", OBSERVED, text, "alert", alert.last_seen_at,
        href=f"/m/alerting/alert/{alert.id}",
    )  # fmt: skip
    report.evidence.append(e)
    report.claims.insert(0, Claim(text, OBSERVED, PROBABLE, (e.id,)))


async def rules_answer(ctx: tools.Ctx, choice: Choice, question: str) -> Report:
    node = choice.node
    if node is not None:
        origin, target = choice.ospf or (None, None)
        report, _ = await engine.ask(
            ctx,
            engine.Scope(
                node.id,
                choice.alert.item_id if choice.alert else None,
                safety.clean(question),
                origin,
                target,
            ),
        )
        await briefing._anomalies(ctx, report, node_id=node.id)
        if choice.interface:  # keep the other interfaces out of the answer
            report.claims = [
                c
                for c in report.claims
                if not c.text.startswith("Interfaz ")
                or c.text.startswith(f"Interfaz {safety.clean(choice.interface)} ")
            ]
    else:
        report = Report(scope={"chat": True}, summary="")
        site_id = choice.site.id if choice.site else None
        # a route question is answered by the route, not by the state of the network
        if choice.alert is None and choice.ospf is None:
            await briefing._nodes(ctx, report, site_id)
            await briefing._alerts(ctx, report, site_id)
            await _down_interfaces(ctx, report, site_id)
            await briefing._events(ctx, report, site_id)
            await briefing._anomalies(ctx, report, site_id=site_id)
        if choice.ospf and not tools.denial(ctx, "ospf"):
            out = await tools.ospf(ctx, *choice.ospf)
            report.evidence.extend(out.evidence)
            report.missing.extend(out.missing)
            if out.evidence:
                last = out.evidence[-1]
                report.claims.append(Claim(last.text, OBSERVED, INDETERMINATE, (last.id,)))
        await _documents(ctx, report, question)
        report.provider = "rules"
        report.tools = list(dict.fromkeys(e.tool for e in report.evidence))
    if choice.alert is not None:
        _alert_claim(ctx, report, choice.alert)
    report.missing.append(
        "Respuesta con reglas, sin modelo: reúne la evidencia del alcance, pero no interpreta "
        "la pregunta libre."
    )
    verify(report)
    known = [c for c in report.claims if c.kind != UNKNOWN]
    if known:
        report.summary = known[0].text
        if len(known) > 1:
            report.summary += f" Además, {len(known) - 1} hallazgo(s) con evidencia."
    else:
        report.summary = "Datos insuficientes: no hay evidencia guardada para este alcance."
        report.confidence = INSUFFICIENT
    return report


_NOTHING_OPEN = re.compile(
    r"\bno (hay|existen|se (registran|encontraron|detectan))\b.{0,40}"
    r"\b(fallas?|alertas?|problemas?|incidentes?)\b",
    re.I,
)


def _finish_failures(report: Report) -> Report:
    verify(report)
    first = report.claims[0] if report.claims else None
    report.summary = first.text if first else "No se pudo consultar las alertas."
    uncovered = any(c.text.startswith(alerts_view.COVERAGE) for c in report.claims)
    if first is None or first.kind == UNKNOWN or uncovered:  # nothing proven, or a blind spot
        report.confidence = INSUFFICIENT
    report.missing = list(dict.fromkeys(report.missing))
    return report


def _in_words(choice: Choice) -> str:
    """The scope inside a sentence: «toda la red», «sitio X», «el equipo Y»."""
    if choice.node is not None:
        return f"el equipo {choice.node.shown_name or choice.node.mgmt_ip}"
    if choice.site is not None:
        return f"el sitio {choice.site.name}"
    return "toda la red"


def alarm_filter(choice: Choice) -> AlertFilter:
    intent = choice.intent or Intent(alarms=True, traps=False, followup=False)
    if choice.alert is not None and not intent.family:
        return AlertFilter(alert_id=choice.alert.id, view="abiertas")
    return AlertFilter(
        view=intent.view,
        hours=intent.hours,
        family=intent.family,
        text=intent.text,
        severity=intent.severity,
        site_id=choice.site.id if choice.site and choice.node is None else None,
        node_id=choice.node.id if choice.node else None,
    )


def _merge_remarks(base: Report, extra: Report) -> None:
    """Add the model's remarks to the server's answer: a fact already listed keeps its one id, a
    repeated sentence is not said twice and a «nothing is open» against the count is refused."""
    counted = base.claims[0].text if base.claims else ""
    known = {e.text: e.id for e in base.evidence}
    same: dict[str, str] = {}
    for e in extra.evidence:
        if e.text in known:
            same[e.id] = known[e.text]
        else:
            known[e.text] = e.id
            base.evidence.append(e)
    said = {c.text for c in base.claims}
    for claim in extra.claims:
        if claim.kind == UNKNOWN or claim.text in said:
            continue
        if _NOTHING_OPEN.search(claim.text) and not counted.startswith("0 "):
            extra.rejected.append(f"Contradice el recuento del servidor: {claim.text[:80]}")
            continue
        refs = tuple(dict.fromkeys(same.get(r, r) for r in claim.refs))
        base.claims.append(Claim(claim.text, claim.kind, claim.confidence, refs, claim.section))
    base.rejected += extra.rejected


async def traps_answer(ctx: tools.Ctx, choice: Choice) -> Report:
    """A question about RECEIVED traps: counted by the server, with what each rule did with them."""
    from ztnms.modules.ai import traps_view

    intent = choice.intent or Intent(alarms=True, traps=True, followup=False)
    hours = intent.hours or 24
    families = alert_query.catalogue(await alert_query.trap_types(ctx.db))
    family = next((f for f in families if f.key == intent.family), None)
    scope = _in_words(choice)
    report = Report(scope={"chat": True}, summary="")
    page = await traps_view.report_traps(ctx, report, intent.family, hours, scope)
    report.provider = "rules"
    report.tools = ["traps_search"]
    report.scope = {
        "chat": True,
        "filter_text": traps_view.describe(family, hours, scope),
        "link": page,
        "filter": {
            "family": intent.family, "text": None, "severity": None, "view": "ventana",
            "hours": hours, "site_id": ctx.site_id, "node_id": ctx.node_id, "traps": True,
        },
    }  # fmt: skip
    return _finish_failures(report)


async def failures_answer(
    ctx: tools.Ctx, backend: Backend | None, choice: Choice, ask: ChatAsk
) -> Report:
    """A question about alarms: the server filters and counts them (no model, no documents) and
    its sentence is the answer. With a model, it may add remarks through the one alerts tool, which
    keeps the same filter."""
    families = alert_query.catalogue(await alert_query.trap_types(ctx.db))
    flt = alarm_filter(choice)
    scope = _in_words(choice)
    ctx.scope_words, ctx.alert_filter = scope, flt
    base = Report(scope={"chat": True}, summary="")
    if choice.alert is not None and not flt.family:
        _alert_claim(ctx, base, choice.alert)
        if choice.node is not None:
            ctx.node_id = choice.node.id
            around = AlertFilter(node_id=choice.node.id)
            ctx.alert_filter = around
            await alerts_view.report_failures(ctx, base, around, "el equipo de la alerta")
    else:
        await alerts_view.report_failures(ctx, base, flt, scope)
    await alerts_view.coverage(ctx, base)
    base.provider = "rules"
    base.tools = ["alerts_search"]
    base.scope = {
        "chat": True,
        "filter_text": alerts_view.describe(flt, families, scope)
        if choice.alert is None or flt.family
        else f"Filtro aplicado: la alerta #{choice.alert.id} y lo abierto en su equipo",
        "link": alerts_view.link(flt),
        "filter": {
            "family": flt.family, "text": flt.text, "severity": flt.severity,
            "view": flt.view if flt.view in ("abiertas", "recientes", "resueltas", "ventana")
            else "abiertas",
            "hours": flt.hours, "site_id": flt.site_id, "node_id": flt.node_id,
            "traps": False,
        },
    }  # fmt: skip
    counted = base.claims[0].text if base.claims else ""
    nothing = counted.startswith("0 ")
    if ask.mode != "agent" or nothing:
        # with no match there is nothing to explain: the server's sentence stays alone
        return _finish_failures(base)
    reason = "el asistente con modelo no está configurado"
    if backend is not None:
        try:
            extra = await agent.run_agent(
                ctx,
                backend,
                f"[{base.scope['filter_text'][:150]}] {ask.question}",
                only=frozenset({"alerts_search"}),
            )
        except (InferenceError, agent.McpError) as exc:
            reason = str(exc)
        else:
            _merge_remarks(base, extra)
            base.provider = extra.provider
            return _finish_failures(base)
    base.missing.insert(0, f"El modelo no intervino: {reason}.")
    return _finish_failures(base)


_ABOUT_THIS = re.compile(
    r"desde cuando|cuanto (tiempo )?lleva|evidencia|que (paso|ocurrio|ha pasado)|historial|"
    r"quien|reconoci|responsable|estado de (la|esta) (alerta|alarma|falla)|detalle"
)
HISTORY_SHOWN = 6


async def alert_answer(ctx: tools.Ctx, alert: Alert) -> Report:
    """About the selected alarm, from what is stored about it: since when, who attends it and the
    evidence (its history, its last reading and the traps it was built from). No model."""
    report = Report(scope={"chat": True, "alert_id": alert.id}, summary="")
    report.provider = "rules"
    report.tools = ["alerts"]
    record = f"/m/alerting/alert/{alert.id}"

    def say(line: str, at: datetime, href: str = record, source: str = "alert") -> None:
        e = ctx.ev(
            "alerts", OBSERVED, line, source, at, href=href,
            suspicious=safety.looks_like_instruction(line),
        )  # fmt: skip
        report.evidence.append(e)
        if not e.suspicious:
            report.claims.append(Claim(line, OBSERVED, PROBABLE, (e.id,)))

    opened = f"{alert.opened_at:%Y-%m-%d %H:%M} UTC"
    if alert.state == "resolved" and alert.resolved_at is not None:
        who = "automáticamente" if alert.resolved_by == "auto" else f"por {alert.resolved_by}"
        timing = f"abierta desde el {opened} hasta el {alert.resolved_at:%Y-%m-%d %H:%M} UTC, "
        timing += f"resuelta {who}"
    else:
        age = tools.age_text(max(0, int((ctx.now - alert.opened_at).total_seconds())))
        care = (
            f"reconocida por {alert.acked_by}" if alert.acked_by else "pendiente, sin responsable"
        )
        timing = f"abierta desde el {opened} ({age}), {care}"
    grade = alerts_view.SEVERITY_ES.get(alert.severity, alert.severity)
    say(
        f"Alerta #{alert.id} «{safety.clean(alert.title)}», severidad {grade}: {timing}.",
        alert.last_seen_at,
    )
    judged = await condition.assess(ctx.db, alert, ctx.now)
    if judged is not None:
        say(f"Condición técnica: {judged.now}", ctx.now, source="alert.condition")
        if judged.trend:
            say(f"Tendencia: {judged.trend}", ctx.now, source="alert.condition")
    reading = alert.detail.get("state") or alert.value
    from_traps = alert.source == "trap"
    origin = "trap recibido" if from_traps else "regla de monitoreo"
    seen = f"{alert.last_seen_at:%Y-%m-%d %H:%M} UTC"
    rule = f"regla {alert.rule_key}" if alert.rule_key else "no consta qué regla"
    line = f"Origen: {origin} ({rule}); " + (
        f"última recepción guardada el {seen}"
        if from_traps
        else f"la alarma se actualizó el {seen} (revisión de lo guardado, no una "
        "consulta al equipo)"
    )
    if reading is not None:
        line += f", valor «{safety.clean(str(reading))[:60]}»"
    say(line + ".", alert.last_seen_at)
    if reach.is_node_alarm(alert) and alert.node_id and ctx.can("core.inventory.view"):
        node = await ctx.db.get(Node, alert.node_id)
        if node is not None:
            polled = await reach.of_node(ctx, node, traps=False)
            data = f"/inventory/nodes/{node.id}/data"
            if polled.failed is not None:
                said = "Último intento sin respuesta válida: "
                said += reach.poll_words(ctx, polled.failed)
                say(said, polled.failed.at, data, "node.mon_status")
            else:
                say(reach.no_failure_words(polled), ctx.now, data, "node.mon_status")
            if polled.ok is not None:
                said = f"Última lectura exitosa: {reach.poll_words(ctx, polled.ok)}"
                say(said, polled.ok.at, data, "node.mon_status")
            else:
                say(reach.no_ok_words(polled), ctx.now, data, "node.mon_status")
    if alert.item_id is not None:
        item = (
            await ctx.db.execute(
                select(MonitoredItem).where(MonitoredItem.catalog_item_id == alert.item_id)
            )
        ).scalar_one_or_none()
        if item is not None and item.last_at is not None:
            value = item.last_text if item.last_text is not None else item.last_value
            say(
                f"Última lectura guardada del ítem: «{safety.clean(str(value))[:60]}» el "
                f"{item.last_at:%Y-%m-%d %H:%M} UTC.",
                item.last_at,
            )
    history = (
        await ctx.db.execute(
            text(
                "SELECT time, message FROM alert_event WHERE alert_id = :a "
                "ORDER BY time DESC, id DESC LIMIT :n"
            ),
            {"a": alert.id, "n": HISTORY_SHOWN},
        )
    ).all()
    for entry in reversed(history):
        say(
            f"Historial {entry.time:%Y-%m-%d %H:%M:%S} UTC: {safety.clean(entry.message)[:160]}",
            entry.time,
        )
    ids = [v for k in ("events", "evidence") for v in (alert.detail.get(k) or []) if
           isinstance(v, int)][-HISTORY_SHOWN:]  # fmt: skip
    traps = (
        await ctx.db.execute(
            text(
                "SELECT id, time, payload FROM alert_event WHERE id = ANY(:ids) "
                "AND kind = 'trap' ORDER BY time, id"
            ),
            {"ids": ids},
        )
    ).all()
    meanings = await trap_view.interpret(ctx.db, [t.payload or {} for t in traps])
    node = await ctx.db.get(Node, alert.node_id) if alert.node_id else None
    equipment = (
        tools.node_name(node) if node and ctx.can("core.inventory.view") else "equipo no visible"
    )
    for trap, meaning in zip(traps, meanings, strict=True):
        query = urlencode({"id": trap.id, "at": trap.time.isoformat()})
        say(
            f"Trap original {trap.time:%Y-%m-%d %H:%M:%S} UTC: "
            f"{safety.clean(meaning.short(equipment))[:200]}",
            trap.time,
            f"/m/alerting/traps/event?{query}",
            "event",
        )
    if not history and not traps:
        report.missing.append("No hay historial ni traps guardados para esta alerta.")
    verify(report)
    report.summary = report.claims[0].text if report.claims else "No hay datos de esta alerta."
    report.scope = {"chat": True, "alert_id": alert.id, "link": record,
                    "filter_text": f"Contexto: alerta #{alert.id}"}  # fmt: skip
    return report


NOT_RUN = (
    "No me conecté al equipo. Para un diagnóstico o una lectura en vivo escriba «Diagnostica este "
    "equipo ahora» o «CPU actual de este equipo» y confirme con el botón."
)


async def answer(ctx: tools.Ctx, backend: Backend | None, choice: Choice, ask: ChatAsk) -> Report:
    report = await _answer(ctx, backend, choice, ask)
    if choice.unrun and choice.node is not None:
        report.missing.append(NOT_RUN)
    return report


async def _answer(ctx: tools.Ctx, backend: Backend | None, choice: Choice, ask: ChatAsk) -> Report:
    """The agent's answer when asked for and available; otherwise the rules, saying why."""
    ctx.site_id = choice.site.id if choice.site else None
    ctx.node_id = choice.node.id if choice.node else None
    if choice.history and choice.targets:
        return await destination.history_of_each(ctx, choice.targets, ask.question)
    if choice.history:
        return await destination.history(ctx, choice.node, choice.alert, ask.question)
    if choice.proposal is not None:
        return Report(scope={"chat": True}, summary=NOT_RUN, provider="rules", missing=[NOT_RUN])
    if choice.alert is not None and choice.ospf is None:
        asked = choice.intent
        rest = diagnosis.asks_rest(ask.question)
        if rest or (diagnosis.asks(ask.question) and not (asked is not None and asked.traps)):
            found = await diagnosis.subject(ctx, choice.alert)
            # naming another type of alarm is a question about that type, not about this alarm
            own = found.family.key if found.family else None
            if rest or asked is None or asked.family in (None, own):
                return await diagnosis.diagnose(
                    ctx, backend, found, ask.question, model=ask.mode == "agent"
                )
        named = choice.intent is not None and (choice.intent.family or choice.intent.traps)
        about = _ABOUT_THIS.search(alert_query.plain(ask.question))
        # without a model there is nothing better to say about it than what is stored
        if not named and (about or ask.mode != "agent" or backend is None):
            return await alert_answer(ctx, choice.alert)
        if not named and choice.intent is None and backend is not None:
            # any other follow-up stays on the picked alarm: its evidence and guide, nothing else
            try:
                return await analysis.analyze(ctx, backend, choice.alert, ask.question)
            except InferenceError as exc:
                report = await alert_answer(ctx, choice.alert)
                report.missing.insert(0, f"El modelo no intervino: {exc}.")
                return report
    if choice.intent is not None and choice.ospf is None:
        if choice.intent.traps and "alerting" in ctx.modules:
            return await traps_answer(ctx, choice)
        return await failures_answer(ctx, backend, choice, ask)
    if ask.mode != "agent":
        return await rules_answer(ctx, choice, ask.question)
    reason = "el asistente con modelo no está configurado"
    if backend is not None:
        context = f"[Alcance elegido por el operador: {choice.label[:90]}] "
        try:
            report = await agent.run_agent(
                ctx,
                backend,
                context + ask.question,
                node_id=choice.node.id if choice.node else None,
            )
            if choice.alert is not None:
                _alert_claim(ctx, report, choice.alert)
                verify(report)
            if choice.alert is not None or choice.site is not None:
                report.missing.append(
                    "El modelo puede consultar datos fuera del alcance elegido: revise las citas."
                )
            return report
        except (InferenceError, agent.McpError) as exc:
            reason = str(exc)
    report = await rules_answer(ctx, choice, ask.question)
    report.missing.insert(0, f"Se respondió con reglas sin modelo: {reason}.")
    return report


__all__ = [
    "ChatAsk",
    "Choice",
    "NotAllowedError",
    "NotFoundError",
    "alert_label",
    "answer",
    "choose",
    "rules_answer",
]
