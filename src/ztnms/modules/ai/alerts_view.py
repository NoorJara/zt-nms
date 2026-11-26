"""What is open, said from one query: the same one the home page list uses (no model, no documents).

Used by the home summary, by the rule-based answers to questions about failures and by the model's
``alerts_search`` tool, so the three can never disagree about a scope. A query that fails says so;
a query that finds nothing says «0 alertas abiertas registradas».
"""

from __future__ import annotations

import re

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from ztnms.core import dashboard
from ztnms.core.models import CatalogItem, MonitoredItem, Node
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
SHOWN = 8
_FAULTS = re.compile(
    r"\b(fallas?|alertas?|alarmas?|incidentes?|problemas?|aver[ií]as?|ca[ií]d[oa]s?)\b", re.I
)
_RESOLVED = re.compile(r"\bres[ou]e?lv|\bresuelt|\bsolucion|\bcerr(ad|aron)", re.I)
_RECENT = re.compile(r"\brecientes?\b|\búltim[oa]s?\b|\bhoy\b", re.I)


def asks_about_failures(question: str) -> bool:
    return bool(_FAULTS.search(question))


def window_of(question: str) -> str:
    """«ahora» (and anything unqualified) is what is open, however old; the others have a window."""
    if _RESOLVED.search(question):
        return "resueltas"  # the last 7 days
    if _RECENT.search(question):
        return "recientes"  # open, plus resolved in the last 24 h
    return "abiertas"


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


async def report_failures(
    ctx: tools.Ctx,
    report: Report,
    scope: str,
    *,
    window: str = "abiertas",
    listed: int = SHOWN,
) -> None:
    """Add to ``report`` the failures of ``ctx``'s scope (site / node), counted by the server."""
    reason = tools.denial(ctx, "alerts")
    if reason:
        report.missing.append(reason)
        report.claims.append(
            Claim(f"No se consultaron las alertas: {reason}", UNKNOWN, INSUFFICIENT)
        )
        return
    try:
        async with ctx.db.begin_nested():  # a failed query must not poison the session
            data = await dashboard.failures(
                ctx.db, view=window, site_id=ctx.site_id, node_id=ctx.node_id, now=ctx.now
            )
    except SQLAlchemyError as exc:
        text_ = f"La consulta de alertas falló ({type(exc).__name__}): no se afirma cuántas hay."
        report.claims.append(Claim(text_, UNKNOWN, INSUFFICIENT))
        report.missing.append(text_)
        return
    counts = data["counts"]
    open_n = counts["abiertas"]
    if open_n:
        order = [*SEVERITY_ES]
        by = ", ".join(
            f"{SEVERITY_ES.get(k, k)}: {n}"
            for k, n in sorted(
                data["open_by_severity"].items(),
                key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order),
            )
        )
        head = (
            f"{_plural(open_n, 'alerta abierta registrada', 'alertas abiertas registradas')} en "
            f"{scope}: {counts['pendientes']} pendientes y {counts['reconocidas']} reconocidas; "
            f"por severidad, {by}. La más antigua se abrió el "
            f"{data['oldest_open']:%Y-%m-%d %H:%M} UTC."
        )
    else:
        head = f"0 alertas abiertas registradas en {scope}."
    if window == "resueltas":
        head = (
            f"{_plural(counts['resueltas'], 'alerta resuelta', 'alertas resueltas')} en los "
            f"últimos 7 días en {scope}. Abiertas ahora: {open_n}."
        )
    elif window == "recientes":
        head += f" Resueltas en las últimas 24 h: {counts['resueltas_24h']}."
    first = ctx.ev("alerts_search", OBSERVED, head, "alert", ctx.now, href="/m/alerting/")
    report.evidence.append(first)
    report.claims.append(Claim(head, OBSERVED, CONFIRMED, (first.id,)))
    for row in data["rows"][:listed]:
        where = row["node_name"] or row["node_ip"] or "sin nodo asociado"
        who = f" por {row['responsible']}" if row["responsible"] else ""
        severity = SEVERITY_ES.get(row["severity"], row["severity"])
        place = f" ({row['site']})" if row["site"] else ""
        line = (
            f"Alerta #{row['id']} de severidad {severity}: "
            f"«{safety.clean(row['title'])[:120]}» en {where}{place}, "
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
    more = data["total"] - len(data["rows"][:listed])
    if listed and more > 0:
        report.missing.append(f"Hay {more} alertas más con este alcance; se muestran {listed}.")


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
    "SEVERITY_ES",
    "STATE_ES",
    "asks_about_failures",
    "coverage",
    "report_failures",
    "window_of",
]
