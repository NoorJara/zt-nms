"""The proactive briefing (M15): what an operator should know on starting a session.

A layer over the same read-only tools and evidence rules as the assistant: it runs when the user
signs in (``ZTNMS_AI_BRIEFING_ON_LOGIN``) or is opened from the menu, shows only what the user's
role and the installed modules allow, and cites every line. It uses no model: the briefing must
exist, be quick and be identical for the same data. An operator can still ask the assistant about
any line.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import func, or_, select

from ztnms.core.models import Alert, CatalogItem, Event, MonitoredItem, Node
from ztnms.core.roles import UserRole
from ztnms.modules.ai import tools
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

SCAN_ITEMS = 20  # gauge items inspected for anomalies: bounded work at every login
EVENT_HOURS = 12
SEVERITY_ORDER = ("critical", "major", "warning", "minor", "info")
SEVERITY_ES = {"critical": "crítica", "warning": "aviso", "info": "informativa"}
STATE_ES = {"active": "pendiente", "acknowledged": "reconocida", "resolved": "resuelta"}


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
    text = f"{total} nodos: " + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) + "."
    e = ctx.ev("briefing", OBSERVED, text, "node", None, href="/inventory/nodes")
    report.evidence.append(e)
    report.claims.append(Claim(text, OBSERVED, PROBABLE, (e.id,)))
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
    rows = (await ctx.db.execute(stmt.order_by(Alert.opened_at.desc()).limit(200))).scalars().all()
    if not rows:
        e = ctx.ev("briefing", OBSERVED, "No hay alertas abiertas.", "alert", None)
        report.evidence.append(e)
        report.claims.append(Claim(e.text, OBSERVED, PROBABLE, (e.id,)))
        return
    by: dict[str, int] = {}
    for a in rows:
        by[a.severity] = by.get(a.severity, 0) + 1
    ordered = sorted(
        by.items(), key=lambda kv: SEVERITY_ORDER.index(kv[0]) if kv[0] in SEVERITY_ORDER else 9
    )
    parts = ", ".join(f"{n} de severidad {SEVERITY_ES.get(s, s)}" for s, n in ordered)
    text = f"{len(rows)} alertas abiertas: {parts}."
    e = ctx.ev("briefing", OBSERVED, text, "alert", rows[0].last_seen_at, href="/m/alerting/")
    report.evidence.append(e)
    report.claims.append(Claim(text, OBSERVED, PROBABLE, (e.id,)))
    report.checks.append(Check("Abrir las alertas", "/m/alerting/"))
    for a in rows[:3]:
        item = ctx.ev(
            "briefing",
            OBSERVED,
            f"Alerta de severidad {SEVERITY_ES.get(a.severity, a.severity)} "
            f"«{a.title[:120]}» ({STATE_ES.get(a.state, a.state)}).",
            "alert",
            a.opened_at,
            href=f"/m/alerting/alert/{a.id}",
        )
        report.evidence.append(item)
        report.claims.append(Claim(item.text, OBSERVED, PROBABLE, (item.id,)))


async def _events(ctx: tools.Ctx, report: Report, site_id: int | None = None) -> None:
    if not ctx.can("core.inventory.view"):
        return
    since = ctx.now - timedelta(hours=EVENT_HOURS)
    stmt = select(Event.severity, func.count()).where(Event.at >= since)
    if site_id:
        stmt = stmt.join(Node, Node.id == Event.node_id).where(Node.site_id == site_id)
    rows = (await ctx.db.execute(stmt.group_by(Event.severity))).all()
    if not rows:
        return
    total = sum(int(n) for _, n in rows)
    text = (
        f"{total} eventos en las últimas {EVENT_HOURS} h: "
        + ", ".join(f"{int(n)} {s}" for s, n in sorted(rows, key=lambda r: str(r[0])))
        + "."
    )
    e = ctx.ev("briefing", OBSERVED, text, "event", None, href="/events")
    report.evidence.append(e)
    report.claims.append(Claim(text, OBSERVED, PROBABLE, (e.id,)))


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
        text = (
            f"{data['metric']}: valor {data.get('current')} fuera de lo habitual según "
            f"{sum(m['state'] == 'departure' for m in data['methods'])} de "
            f"{sum(m['state'] != 'insufficient' for m in data['methods'])} detectores."
        )
        e = ctx.ev(
            "briefing", OBSERVED, text, "sample", None,
            href=f"/inventory/nodes/{data['node_id']}/data",
        )  # fmt: skip
        report.evidence.append(e)
        report.claims.append(Claim(text, INFERRED, PROBABLE, (e.id,)))
    if flagged > 3:
        report.missing.append(
            f"Hay {flagged - 3} series más con desvío; se muestran las 3 primeras."
        )


async def build(ctx: tools.Ctx, *, assistant_state: str | None = None) -> Report:
    """The briefing for this user. ``assistant_state`` is added for administrators only."""
    report = Report(scope={"briefing": True}, summary="")
    await _nodes(ctx, report)
    await _alerts(ctx, report)
    await _events(ctx, report)
    await _anomalies(ctx, report)
    if ctx.role.at_least(UserRole.ADMIN) and assistant_state:
        e = ctx.ev(
            "briefing", OBSERVED, assistant_state, "ai_backend_config", None, href="/m/ai/settings"
        )
        report.evidence.append(e)
        report.claims.append(Claim(assistant_state, OBSERVED, PROBABLE, (e.id,)))
    report.provider = "rules"
    report.tools = ["briefing"]
    verify(report)
    known = [c for c in report.claims if c.kind != UNKNOWN]
    report.summary = (
        known[0].text if known else "No hay datos suficientes para un resumen de inicio."
    )
    return report
