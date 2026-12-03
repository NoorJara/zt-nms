"""What the alarms of a filtered scope are, said from the one shared query (no model, no documents).

Used by the home summary, by the answers to questions about failures and by the model's
``alerts_search`` tool, so the three never disagree. A query that fails says so; a verified zero
says «0 alertas…»; a type nothing can raise says the data are insufficient.
"""

from __future__ import annotations

from collections.abc import Sequence
from urllib.parse import urlencode

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from ztnms.core import alert_query
from ztnms.core.alert_query import AlertFilter, Family
from ztnms.core.models import AlertRule, CatalogItem, MonitoredItem, Node
from ztnms.modules.ai import safety, tools
from ztnms.modules.ai.model import (
    CONFIRMED,
    INSUFFICIENT,
    OBSERVED,
    PROBABLE,
    UNKNOWN,
    Claim,
    Report,
)

SEVERITY_ES = {"critical": "crítica", "warning": "aviso", "info": "informativa"}
STATE_ES = {"active": "pendiente", "acknowledged": "reconocida", "resolved": "resuelta"}
SHOWN = 5
COVERAGE = "Limitación de cobertura:"
GROUPS = 8
SITES_SHOWN = 4


def link(flt: AlertFilter) -> str:
    """The alerts screen with exactly this filter."""
    if flt.alert_id:
        return f"/m/alerting/alert/{flt.alert_id}"
    pairs = {
        "ventana": flt.view,
        "horas": flt.hours if flt.view == "ventana" else None,
        "tipo": flt.family,
        "q": flt.text,
        "severity": flt.severity,
        "sitio_id": flt.site_id,
        "nodo_id": flt.node_id,
    }
    return "/m/alerting/?" + urlencode({k: v for k, v in pairs.items() if v})


def type_name(flt: AlertFilter, families: Sequence[Family]) -> str | None:
    if flt.family:
        return next((f.label for f in families if f.key == flt.family), flt.family)
    return f"texto «{flt.text}»" if flt.text else None


def window_words(flt: AlertFilter) -> str:
    if flt.view == "ventana":
        hours = flt.hours or 24
        span = f"{hours // 24} días" if hours >= 48 and hours % 24 == 0 else f"{hours} h"
        return f"con apertura o resolución en las últimas {span}"
    return {
        "abiertas": "abiertas ahora",
        "recientes": "abiertas o resueltas en las últimas 24 h",
        "resueltas": "resueltas en los últimos 7 días",
        "pendientes": "pendientes",
        "reconocidas": "reconocidas",
    }.get(flt.view, flt.view)


def describe(flt: AlertFilter, families: Sequence[Family], scope: str) -> str:
    """The filter that was applied, in words, shown with every answer."""
    parts = [window_words(flt)]
    kind = type_name(flt, families)
    parts.append(f"tipo {kind}" if kind else "todos los tipos")
    if flt.severity:
        parts.append(f"severidad {SEVERITY_ES.get(flt.severity, flt.severity)}")
    parts.append(scope)
    return "Filtro aplicado: " + " · ".join(parts)


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


async def _can_be_raised(ctx: tools.Ctx, family: Family) -> bool:
    """Whether anything could open an alarm of this type: otherwise «0» proves nothing."""
    if family.rules or family.key == "loop":
        enabled = await alert_query.trap_types(ctx.db)
        if family.key == "loop" or any(t.enabled and t.id in family.rules for t in enabled):
            return True
    ever = await alert_query.search(
        ctx.db, AlertFilter(view="todas", family=family.key), now=ctx.now, limit=1
    )
    if ever["total"]:
        return True
    if not family.metrics:
        return False
    custom = (await ctx.db.execute(select(AlertRule.metric_key).where(AlertRule.enabled))).scalars()
    metrics = list(custom)
    if "alerting" in ctx.modules:
        from ztnms.modules.alerting import rules as alert_rules_file

        metrics += [r.metric for r in alert_rules_file.load_defaults() if r.enabled]
    return any(m.startswith(p) for m in metrics for p in family.metrics)


def _say(ctx: tools.Ctx, report: Report, line: str, href: str, level: str = PROBABLE) -> None:
    e = ctx.ev("alerts_search", OBSERVED, line, "alert", ctx.now, href=href)
    report.evidence.append(e)
    report.claims.append(Claim(line, OBSERVED, level, (e.id,)))


async def report_failures(
    ctx: tools.Ctx,
    report: Report,
    flt: AlertFilter,
    scope: str,
    *,
    listed: int = SHOWN,
    grouped: bool = True,
) -> None:
    """Add to ``report`` the alarms of ``flt``, counted by the server."""
    reason = tools.denial(ctx, "alerts")
    if reason:
        report.missing.append(reason)
        report.claims.append(
            Claim(f"No se consultaron las alertas: {reason}", UNKNOWN, INSUFFICIENT)
        )
        return
    try:
        async with ctx.db.begin_nested():  # a failed query must not poison the session
            families = alert_query.catalogue(await alert_query.trap_types(ctx.db))
            data = await alert_query.search(
                ctx.db, flt, now=ctx.now, limit=max(listed, 1), families=families
            )
            await _write(ctx, report, flt, scope, families, data, listed, grouped)
    except SQLAlchemyError as exc:
        text_ = f"La consulta de alertas falló ({type(exc).__name__}): no se afirma cuántas hay."
        report.claims.clear()
        report.claims.append(Claim(text_, UNKNOWN, INSUFFICIENT))
        report.missing.append(text_)


def _zero(ctx: tools.Ctx, flt: AlertFilter, families: Sequence[Family], scope: str) -> str:
    """«0 alertas LLDP abiertas registradas en toda la red (…)»."""
    named = next((f.label for f in families if f.key == flt.family), None)
    what = "0 alertas"
    if named:
        what += f" {named}"
    if flt.view == "abiertas":
        what += " abiertas registradas"
    if flt.text:
        what += f" con el texto «{flt.text}»"
    if flt.severity:
        what += f" de severidad {SEVERITY_ES.get(flt.severity, flt.severity)}"
    if flt.view != "abiertas":
        what += f" {window_words(flt)}"
    return f"{what} en {scope} (consulta del {ctx.now:%Y-%m-%d} a las {ctx.now:%H:%M} UTC)."


async def _write(
    ctx: tools.Ctx,
    report: Report,
    flt: AlertFilter,
    scope: str,
    families: list[Family],
    data: dict[str, object],
    listed: int,
    grouped: bool,
) -> None:
    href = link(flt)
    total = int(data["total"])  # type: ignore[call-overload]
    kind = type_name(flt, families)
    of_type = f" de tipo {kind}" if flt.family else f" con el {kind}" if flt.text else ""
    severity = f" de severidad {SEVERITY_ES[flt.severity]}" if flt.severity else ""
    noun = _plural(total, "alerta", "alertas")
    if flt.view == "abiertas":
        head = f"{noun} abiertas registradas{of_type}{severity} en {scope}"
        if total == 1:
            head = f"1 alerta abierta registrada{of_type}{severity} en {scope}"
    else:
        head = f"{noun}{of_type}{severity} {window_words(flt)} en {scope}"
    counts: dict[str, int] = data["counts"]  # type: ignore[assignment]
    if total and flt.view == "abiertas":
        by_state: dict[str, int] = {}
        for row in data["rows"]:  # type: ignore[attr-defined]
            by_state[row["state"]] = by_state.get(row["state"], 0) + 1
        order = [*SEVERITY_ES]
        sev = ", ".join(
            f"{SEVERITY_ES.get(k, k)}: {n}"
            for k, n in sorted(
                data["severities"].items(),  # type: ignore[attr-defined]
                key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order),
            )
        )
        head += (
            f": {counts['pendientes']} pendientes y {counts['reconocidas']} reconocidas; por "
            f"severidad, {sev}. La más antigua se abrió el {data['oldest']:%Y-%m-%d %H:%M} UTC."
        )
    elif total:
        head += f": {data['open']} siguen abiertas."
    else:
        head += "."
    if flt.view == "ventana" and counts["abiertas"] > int(data["open"]):  # type: ignore[call-overload]
        older = counts["abiertas"] - int(data["open"])  # type: ignore[call-overload]
        head += f" Además hay {older} abiertas desde antes de esa ventana."
    elif flt.view == "recientes":
        head += f" Resueltas en las últimas 24 h: {counts['resueltas_24h']}."

    family = next((f for f in families if f.key == flt.family), None)
    if not total:  # a verified zero: said first, with its scope and its hour
        head = _zero(ctx, flt, families, scope)
    _say(ctx, report, head, href, CONFIRMED)
    if not total and family is not None and not await _can_be_raised(ctx, family):
        line = (
            f"{COVERAGE} no hay ninguna regla activa que genere alertas {family.label}, así que "
            f"este 0 no demuestra que no haya fallas {family.label}. Para vigilarlas cree una "
            "regla (de trap o de métrica) que genere la alarma."
        )
        e = ctx.ev("alerts_search", OBSERVED, line, "alert", ctx.now, href="/m/alerting/rules")
        report.evidence.append(e)
        report.claims.append(Claim(line, UNKNOWN, INSUFFICIENT, (e.id,)))
    if flt.text:
        looked = (
            "se buscó ese texto en el título de las alarmas, lo que puede omitir o incluir de más."
        )
        report.missing.append(
            safety.note(
                f"No hay un tipo guardado llamado «{safety.quoted(flt.text)}»: {looked}",
                f"No hay un tipo guardado así: {looked}",
            )
        )
    if grouped and total > 1:
        groups = data["by_failure"]
        for name, n, places in groups[:GROUPS]:  # type: ignore[index]
            where = ", ".join(f"{safety.clean(s)}: {c}" for s, c in places[:SITES_SHOWN])
            more = len(places) - SITES_SHOWN
            where += f" y {more} sitios más" if more > 0 else ""
            _say(ctx, report, f"{safety.clean(name)}: {n} ({where}).", href)
        if len(groups) > GROUPS:  # type: ignore[arg-type]
            report.missing.append(f"Hay {len(groups) - GROUPS} clases de falla más: vea la lista.")  # type: ignore[arg-type]
    rows = data["rows"][:listed]  # type: ignore[index]
    for row in rows:
        place = f" ({row['site']})" if row["site"] else ""
        who = f" por {row['responsible']}" if row["responsible"] else ""
        grade = SEVERITY_ES.get(row["severity"], row["severity"])
        line = (
            f"Alerta #{row['id']} de severidad {grade}: "
            f"«{safety.clean(row['title'])[:120]}» en "
            f"{row['node_name'] or row['node_ip'] or 'sin nodo asociado'}{place}, "
            f"{STATE_ES.get(row['state'], row['state'])}{who}, abierta el "
            f"{row['since']:%Y-%m-%d %H:%M} UTC."
        )
        e = ctx.ev(
            "alerts_search", OBSERVED, line, "alert", row["since"],
            href=f"/m/alerting/alert/{row['id']}",
            suspicious=safety.looks_like_instruction(row["title"]),
        )  # fmt: skip
        report.evidence.append(e)
        if not e.suspicious:
            report.claims.append(Claim(line, OBSERVED, PROBABLE, (e.id,)))
    if listed and total > len(rows):
        report.missing.append(
            f"Se muestran {len(rows)} ejemplos de {total}; «Ver alertas» abre las {total}."
        )


async def coverage(ctx: tools.Ctx, report: Report) -> None:
    """Said apart from the failures: what is not being watched, or not lately."""
    if not ctx.can("core.inventory.view"):
        return
    nodes = select(Node.mon_status, func.count()).where(Node.origin != "internal")
    stale = (
        select(func.count(), func.count(func.distinct(Node.id)))
        .select_from(MonitoredItem)
        .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
        .join(Node, Node.id == CatalogItem.node_id)
        .where(
            Node.origin != "internal",
            MonitoredItem.enabled,
            CatalogItem.gone_at.is_(None),
            text(
                "(monitored_item.last_at IS NULL OR monitored_item.last_at < "
                ":now - make_interval(secs => monitored_item.interval_s * 3))"
            ).bindparams(now=ctx.now),
        )
    )
    if ctx.site_id:
        nodes, stale = (
            nodes.where(Node.site_id == ctx.site_id),
            stale.where(Node.site_id == ctx.site_id),
        )
    if ctx.node_id:
        nodes, stale = nodes.where(Node.id == ctx.node_id), stale.where(Node.id == ctx.node_id)
    by = {str(k): int(v) for k, v in (await ctx.db.execute(nodes.group_by(Node.mon_status))).all()}
    total = sum(by.values())
    if not total:
        report.missing.append("No hay nodos registrados en este alcance: nada se está vigilando.")
        return
    if by.get("unmonitored"):
        report.missing.append(
            f"{_plural(by['unmonitored'], 'nodo sin monitorear', 'nodos sin monitorear')} de "
            f"{total}: sus fallas pueden no estar registradas."
        )
    items, affected = (await ctx.db.execute(stale)).one()
    if items:
        report.missing.append(
            f"{items} ítems sin muestra reciente (más de 3 intervalos) en "
            f"{_plural(affected, 'nodo', 'nodos')}: los datos pueden ser antiguos."
        )


__all__ = [
    "COVERAGE",
    "SEVERITY_ES",
    "STATE_ES",
    "coverage",
    "describe",
    "link",
    "report_failures",
    "type_name",
]
