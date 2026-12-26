"""The proactive briefing (M15): what an operator should know on starting a session or taking
over a shift: what is pending, what changed in the period and what the saved state says now.

A layer over the same read-only tools and evidence rules as the assistant: it runs when the user
signs in (``ZTNMS_AI_BRIEFING_ON_LOGIN``) or is opened from the menu, shows only what the user's
role and the installed modules allow, and cites every line. It uses no model: the briefing must
exist, be quick and be identical for the same data. An operator can still ask the assistant about
any line.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

from sqlalchemy import case, func, or_, select, text

from ztnms.core import alert_closure
from ztnms.core.models import Alert, CatalogItem, Event, MonitoredItem, Node
from ztnms.core.roles import UserRole
from ztnms.i18n import translate_text as _t
from ztnms.modules.ai import safety, tools
from ztnms.modules.ai.alerts_view import SEVERITY_ES, STATE_ES
from ztnms.modules.ai.model import (
    INFERRED,
    OBSERVED,
    PROBABLE,
    UNKNOWN,
    Check,
    Claim,
    Report,
    verify,
)
from ztnms.modules.ai.series_choice import metric_name

SCAN_ITEMS = 20  # gauge items inspected for anomalies: bounded work at every login
EVENT_HOURS = 12
PERIODS = (8, 12, 24, 168)  # the handover periods offered, in hours
MAX_DETAIL = 10  # open alerts listed one by one; the total is always said and linked
MAX_CHANGES = 15
SEVERITY_ORDER = ("critical", "major", "warning", "minor", "info")
# the saved states in the operator's words: (one, several)
NODE_WORDS = {
    "up": ("responde", "responden"),
    "down": ("sin respuesta", "sin respuesta"),
    "warning": ("con aviso", "con aviso"),
    "unmonitored": ("sin monitorear", "sin monitorear"),
    "unknown": ("sin estado registrado", "sin estado registrado"),
}
EVENT_WORDS = {
    "critical": ("crítico", "críticos"),
    "error": ("de error", "de error"),
    "major": ("mayor", "mayores"),
    "warn": ("de aviso", "de aviso"),
    "warning": ("de aviso", "de aviso"),
    "minor": ("menor", "menores"),
    "info": ("informativo", "informativos"),
}
CHANGE_WORDS = {
    "opened": "Abierta",
    "resolved": "Cerrada",
    "acked": "Reconocida",
    "escalated": "Subió de severidad",
    "de-escalated": "Bajó de severidad",
    "loop_reopened": "Reabierta",
}


def _severity_count(n: int, severity: str) -> str:
    # Whole phrases per severity (a generic "%(n)s de severidad %(s)s" would also match the
    # sentence of every alert line).
    phrase = {
        "crítica": _t("de severidad crítica"),
        "aviso": _t("de severidad aviso"),
        "informativa": _t("de severidad informativa"),
    }.get(severity)
    return f"{n} {phrase}" if phrase else f"{n} {_t('de severidad')} {severity}"


def _counted(counts: dict[str, int], words: dict[str, tuple[str, str]]) -> str:
    order = list(words)
    parts = sorted(counts.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 99)
    return ", ".join(f"{n} {_t(words.get(k, (k, k))[n != 1])}" for k, n in parts)


async def _nodes(ctx: tools.Ctx, report: Report, site_id: int | None = None) -> None:
    if not ctx.can("core.inventory.view"):
        report.missing.append("Nodos: su rol no tiene permiso para esta fuente.")
        return
    stmt = select(Node.mon_status, func.count()).where(Node.origin != "internal")
    if site_id:
        stmt = stmt.where(Node.site_id == site_id)
    rows = (await ctx.db.execute(stmt.group_by(Node.mon_status))).all()
    counts = {str(status or "unknown"): int(n) for status, n in rows}
    total = sum(counts.values())
    if not total:
        empty = "El sitio no tiene nodos." if site_id else "No hay nodos registrados todavía."
        report.claims.append(Claim(empty, UNKNOWN, "insufficient"))
        return
    down = counts.get("down", 0)
    said = (_t("%(n)s nodo: %(c)s.") if total == 1 else _t("%(n)s nodos: %(c)s.")) % {
        "n": total,
        "c": _counted(counts, NODE_WORDS),
    }
    e = ctx.ev("briefing", OBSERVED, said, "node", None, href="/inventory/nodes")
    report.evidence.append(e)
    report.claims.append(Claim(said, OBSERVED, PROBABLE, (e.id,)))
    if down:
        report.checks.append(Check("Ver los nodos sin respuesta", "/inventory/nodes?status=down"))


async def _alerts(ctx: tools.Ctx, report: Report, site_id: int | None = None) -> None:
    reason = tools.denial(ctx, "alerts")
    if reason:
        report.missing.append(reason)
        return
    stmt = select(Alert).where(Alert.state != "resolved")
    if site_id:  # a loop incident has no node: its dedup key carries the site
        stmt = stmt.outerjoin(Node, Node.id == Alert.node_id).where(
            or_(Node.site_id == site_id, Alert.dedup_key.like(f"trap:loop:{site_id}:%"))
        )
    by_severity = (
        await ctx.db.execute(select(stmt.subquery().c.severity, func.count()).group_by(text("1")))
    ).all()
    by = {str(s): int(n) for s, n in by_severity}
    total = sum(by.values())
    if not total:
        e = ctx.ev("briefing", OBSERVED, "No hay alertas abiertas.", "alert", None)
        report.evidence.append(e)
        report.claims.append(Claim(e.text, OBSERVED, PROBABLE, (e.id,)))
        return
    rank = case(
        {name: position for position, name in enumerate(SEVERITY_ORDER)},
        value=Alert.severity, else_=len(SEVERITY_ORDER),
    )  # fmt: skip
    rows = (
        (await ctx.db.execute(stmt.order_by(rank, Alert.opened_at.desc()).limit(MAX_DETAIL)))
        .scalars()
        .all()
    )
    ordered = sorted(
        by.items(), key=lambda kv: SEVERITY_ORDER.index(kv[0]) if kv[0] in SEVERITY_ORDER else 9
    )
    parts = ", ".join(_severity_count(n, SEVERITY_ES.get(s, s)) for s, n in ordered)
    said = (
        _t("%(total)s alerta abierta: %(parts)s.")
        if total == 1
        else _t("%(total)s alertas abiertas: %(parts)s.")
    ) % {"total": total, "parts": parts}
    newest = max(a.last_seen_at for a in rows)
    e = ctx.ev("briefing", OBSERVED, said, "alert", newest, href="/m/alerting/")
    report.evidence.append(e)
    report.claims.append(Claim(said, OBSERVED, PROBABLE, (e.id,)))
    label = (
        _t("Abrir la alerta")
        if total == 1
        else _t("Abrir las %(total)s alertas abiertas") % {"total": total}
    )
    report.checks.append(Check(label, "/m/alerting/"))
    for a in rows:
        state = STATE_ES.get(a.state, a.state)
        if a.state == "acknowledged" and a.acked_by:
            state += f" por {a.acked_by}"
        item = ctx.ev(
            "briefing",
            OBSERVED,
            f"Alerta de severidad {SEVERITY_ES.get(a.severity, a.severity)} "
            f"«{a.title[:120]}» ({state}) · #{a.id}, abierta el "
            f"{a.opened_at:%Y-%m-%d %H:%M} UTC.",
            "alert",
            a.opened_at,
            href=f"/m/alerting/alert/{a.id}",
        )
        report.evidence.append(item)
        report.claims.append(Claim(item.text, OBSERVED, PROBABLE, (item.id,)))
    if total > len(rows):
        report.missing.append(
            f"Se detallan {len(rows)} de {total} alertas abiertas (límite de esta pantalla); "
            "el total está en Alertas."
        )


async def _changes(ctx: tools.Ctx, report: Report, hours: int) -> None:
    """What happened to the alarms in the period, from their append-only history."""
    if tools.denial(ctx, "alerts"):
        return  # already said with the open alerts
    params = {"since": ctx.now - timedelta(hours=hours), "kinds": list(CHANGE_WORDS)}
    where = "e.kind = ANY(:kinds) AND e.time >= :since AND e.alert_id IS NOT NULL"
    counts = {
        str(kind): int(n)
        for kind, n in await ctx.db.execute(
            text(f"SELECT e.kind, count(*) FROM alert_event e WHERE {where} GROUP BY 1"),  # noqa: S608
            params,
        )
    }
    if not counts:
        said = f"No hay cambios de alarmas registrados en las últimas {hours} h."
        e = ctx.ev("briefing", OBSERVED, said, "alert_event", None, href="/m/alerting/?view=all")
        report.evidence.append(e)
        report.claims.append(Claim(said, OBSERVED, PROBABLE, (e.id,)))
        return
    words = {
        "opened": ("apertura", "aperturas"),
        "resolved": ("cierre", "cierres"),
        "acked": ("reconocimiento", "reconocimientos"),
        "escalated": ("subida de severidad", "subidas de severidad"),
        "de-escalated": ("bajada de severidad", "bajadas de severidad"),
        "loop_reopened": ("reapertura", "reaperturas"),
    }
    total = sum(counts.values())
    said = f"Cambios de alarmas en las últimas {hours} h: {_counted(counts, words)}."
    e = ctx.ev("briefing", OBSERVED, said, "alert_event", None, href="/m/alerting/?view=all")
    report.evidence.append(e)
    report.claims.append(Claim(said, OBSERVED, PROBABLE, (e.id,)))
    rows = await ctx.db.execute(
        text(
            "SELECT e.time, e.kind, e.alert_id, e.payload, e.author, a.title "  # noqa: S608
            f"FROM alert_event e JOIN alert a ON a.id = e.alert_id WHERE {where} "
            "ORDER BY e.time DESC, e.id DESC LIMIT :limit"
        ),
        {**params, "limit": MAX_CHANGES},
    )
    shown = 0
    for row in rows:
        shown += 1
        payload = row.payload or {}
        line = (
            f"{row.time:%Y-%m-%d %H:%M} UTC · {CHANGE_WORDS[row.kind]}: "
            f"#{row.alert_id} «{safety.clean(row.title)[:120]}»"
        )
        if row.kind == "resolved":
            by, reason = payload.get("by"), str(payload.get("reason") or "")
            line += f" — {alert_closure.label(reason, by)}"
            if reason:
                line += f" ({safety.clean(reason)[:200]})"
        elif row.author:
            line += f" por {safety.clean(row.author)[:64]}"
        item = ctx.ev(
            "briefing", OBSERVED, line + ".", "alert_event", row.time,
            href=f"/m/alerting/alert/{row.alert_id}",
        )  # fmt: skip
        report.evidence.append(item)
        report.claims.append(Claim(item.text, OBSERVED, PROBABLE, (item.id,)))
    if total > shown:
        report.missing.append(
            f"Se listan los {shown} cambios más recientes de {total} del período."
        )


async def _events(
    ctx: tools.Ctx, report: Report, site_id: int | None = None, hours: int = EVENT_HOURS
) -> None:
    if not ctx.can("core.inventory.view"):
        return
    since = ctx.now - timedelta(hours=hours)
    stmt = select(Event.severity, func.count()).where(Event.at >= since)
    if site_id:
        stmt = stmt.join(Node, Node.id == Event.node_id).where(Node.site_id == site_id)
    rows = (await ctx.db.execute(stmt.group_by(Event.severity))).all()
    if not rows:
        return
    total = sum(int(n) for _, n in rows)
    counts = _counted({str(s): int(n) for s, n in rows}, EVENT_WORDS)
    word = "evento registrado" if total == 1 else "eventos registrados"
    said = f"{total} {word} en las últimas {hours} h: {counts}."
    e = ctx.ev("briefing", OBSERVED, said, "event", None, href="/events")
    report.evidence.append(e)
    report.claims.append(Claim(said, OBSERVED, PROBABLE, (e.id,)))


async def _anomalies(
    ctx: tools.Ctx,
    report: Report,
    site_id: int | None = None,
    node_id: int | None = None,
) -> None:
    """Operators and above: gauge series whose last value departs by the consensus of detectors."""
    if not ctx.role.at_least(UserRole.OPERATOR) or tools.denial(ctx, "anomaly"):
        return
    stmt = (
        select(CatalogItem.id)
        .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .join(Node, Node.id == CatalogItem.node_id)
        .where(
            Node.origin != "internal",  # the NMS's own series belong to «Sistema», not here
            MonitoredItem.enabled,
            CatalogItem.gone_at.is_(None),
            CatalogItem.value_type == "gauge",
            MonitoredItem.last_at.is_not(None),
        )
    )
    if site_id:
        stmt = stmt.where(Node.site_id == site_id)
    if node_id:
        stmt = stmt.where(Node.id == node_id)
    ids = (
        (await ctx.db.execute(stmt.order_by(MonitoredItem.last_at.desc()).limit(SCAN_ITEMS)))
        .scalars()
        .all()
    )
    flagged = 0
    for item_id in ids:
        data: dict[str, Any] = await tools.anomaly_for_item(ctx.db, item_id)
        if data.get("consensus") != "departure":
            continue
        flagged += 1
        if flagged > 3:
            continue
        ran = sum(m["state"] != "insufficient" for m in data["methods"])
        said = (
            f"{metric_name(data['metric'])}: valor {data.get('current')} fuera de lo habitual "
            f"según {sum(m['state'] == 'departure' for m in data['methods'])} de {ran} detectores."
        )
        e = ctx.ev(
            "briefing", OBSERVED, said, "sample", None, href=f"/m/ai/?item={item_id}"
        )  # fmt: skip
        report.evidence.append(e)
        report.claims.append(Claim(said, INFERRED, PROBABLE, (e.id,)))
    if flagged > 3:
        report.missing.append(
            f"Hay {flagged - 3} series más con desvío; se muestran las 3 primeras."
        )


def _in_section(report: Report, start: int, section: str) -> None:
    report.claims[start:] = [replace(c, section=section) for c in report.claims[start:]]


async def build(
    ctx: tools.Ctx, *, assistant_state: str | None = None, hours: int = EVENT_HOURS
) -> Report:
    """The briefing for this user over the last ``hours``. ``assistant_state`` is added for
    administrators only."""
    report = Report(scope={"briefing": True, "hours": hours}, summary="")
    await _alerts(ctx, report)
    _in_section(report, 0, "pending")
    start = len(report.claims)
    await _changes(ctx, report, hours)
    await _events(ctx, report, hours=hours)
    _in_section(report, start, "changes")
    start = len(report.claims)
    await _nodes(ctx, report)
    await _anomalies(ctx, report)
    if ctx.role.at_least(UserRole.ADMIN) and assistant_state:
        e = ctx.ev(
            "briefing", OBSERVED, assistant_state, "ai_backend_config", None, href="/m/ai/settings"
        )
        report.evidence.append(e)
        report.claims.append(Claim(assistant_state, OBSERVED, PROBABLE, (e.id,)))
    _in_section(report, start, "state")
    report.provider = "rules"
    report.tools = ["briefing"]
    verify(report)
    known = [c for c in report.claims if c.kind != UNKNOWN]
    report.summary = (
        known[0].text if known else "No hay datos suficientes para un resumen de inicio."
    )
    return report


def _catalog_only() -> None:  # never called: the extractor harvests the words of the dicts above
    _t("responde")
    _t("responden")
    _t("sin respuesta")
    _t("con aviso")
    _t("sin monitorear")
    _t("sin estado registrado")
