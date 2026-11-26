"""«Did traps of this type arrive?»: receptions and alarms are two different facts, both counted
from stored data. Which traps are of a type is what the operator's rules (or M17's mappings) say;
without either, zt-nms cannot know and says so."""

from __future__ import annotations

from collections import Counter

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from ztnms.core import alert_query
from ztnms.core.alert_query import Family
from ztnms.core.models import TrapRule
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
from ztnms.modules.alerting import trap_engine
from ztnms.modules.alerting import trap_rules as logic

EXAMPLES = 5
LOOP_SIGNALS = {"macflap": ("mac_flap",), "loop": ("guard", "mac_flap", "storm", "stp")}


def _say(ctx: tools.Ctx, report: Report, line: str, href: str, level: str = PROBABLE) -> None:
    e = ctx.ev("traps_search", OBSERVED, line, "event", ctx.now, href=href)
    report.evidence.append(e)
    report.claims.append(Claim(line, OBSERVED, level, (e.id,)))


def _trap_link(event: logic.Event) -> str:
    return f"/m/alerting/traps/event?id={event.id}&at={event.at.isoformat().replace('+', '%2B')}"


def _in_scope(ctx: tools.Ctx, events: list[logic.Event]) -> list[logic.Event]:
    return [
        e
        for e in events
        if (not ctx.site_id or e.site_id == ctx.site_id)
        and (not ctx.node_id or e.node_id == ctx.node_id)
    ]


async def report_traps(
    ctx: tools.Ctx, report: Report, family_key: str | None, hours: int, scope: str
) -> str:
    """Fill ``report`` and return the page that lists these traps."""
    page = f"/m/alerting/traps?hours={min(hours, 720)}"
    reason = tools.denial(ctx, "traps")
    if reason:
        report.claims.append(Claim(f"No se consultaron los traps: {reason}", UNKNOWN, INSUFFICIENT))
        report.missing.append(reason)
        return page
    try:
        async with ctx.db.begin_nested():
            return await _write(ctx, report, family_key, hours, scope, page)
    except SQLAlchemyError as exc:
        line = f"La consulta de traps falló ({type(exc).__name__}): no se afirma cuántos llegaron."
        report.claims.clear()
        report.claims.append(Claim(line, UNKNOWN, INSUFFICIENT))
        report.missing.append(line)
        return page


async def _write(
    ctx: tools.Ctx, report: Report, family_key: str | None, hours: int, scope: str, page: str
) -> str:
    families = alert_query.catalogue(await alert_query.trap_types(ctx.db))
    family = next((f for f in families if f.key == family_key), None)
    window = f"en las últimas {hours} h" if hours != 1 else "en la última hora"
    if family is None:
        rows = (
            await ctx.db.execute(
                text(
                    "SELECT coalesce(e.payload->>'trap_name', e.payload->>'trap_oid') AS kind, "
                    "count(*) AS n FROM alert_event e LEFT JOIN node n ON n.id = e.node_id "
                    "WHERE e.kind = 'trap' AND e.time >= now() - make_interval(hours => :h) "
                    "AND (CAST(:site AS integer) IS NULL OR n.site_id = :site) "
                    "AND (CAST(:node AS integer) IS NULL OR e.node_id = :node) "
                    "GROUP BY 1 ORDER BY 2 DESC LIMIT 20"
                ),
                {"h": hours, "site": ctx.site_id, "node": ctx.node_id},
            )
        ).all()
        total = sum(int(r.n) for r in rows)
        kinds = "; ".join(f"{safety.clean(str(r.kind))[:80]}: {r.n}" for r in rows[:8])
        _say(
            ctx, report,
            f"{total} traps recibidos {window} en {scope}" + (f": {kinds}." if kinds else "."),
            page, CONFIRMED,
        )  # fmt: skip
        return page
    stored = (
        (await ctx.db.scalars(select(TrapRule).where(TrapRule.id.in_(family.rules)))).all()
        if family.rules
        else []
    )
    rules = [trap_engine.as_rule(r) for r in stored]
    enabled = {r.id: r.enabled for r in stored}
    # the receiver only counts what arrived since the rule was last activated
    since = {r.id: r.activated_at for r in stored if r.enabled and r.activated_at}
    signals = LOOP_SIGNALS.get(family.key, ())
    mapped = 0
    if signals:
        mapped = int(
            (
                await ctx.db.execute(
                    text(
                        "SELECT count(*) FROM alert_event e LEFT JOIN node n ON n.id = e.node_id "
                        "WHERE e.kind = 'trap' AND e.payload->'loop'->>'kind' = ANY(:kinds) "
                        "AND e.time >= now() - make_interval(hours => :h) "
                        "AND (CAST(:site AS integer) IS NULL OR n.site_id = :site) "
                        "AND (CAST(:node AS integer) IS NULL OR e.node_id = :node)"
                    ),
                    {"kinds": list(signals), "h": hours, "site": ctx.site_id,
                     "node": ctx.node_id},
                )
            ).scalar_one()
        )  # fmt: skip
    if not rules and not mapped:
        line = (
            f"Datos insuficientes sobre {family.label}: no hay ninguna regla de trap ni un mapeo "
            f"que defina qué traps lo son, así que no se puede afirmar si llegaron {window}."
        )
        report.claims.append(Claim(line, UNKNOWN, INSUFFICIENT))
        report.missing.append("Abra un trap recibido y cree la regla desde él.")
        return page
    matched: dict[int, logic.Event] = {}
    notes: list[tuple[str, str]] = []
    summarised = 0
    for rule in rules:
        oids = [rule.trap_oid]
        if rule.definition.recovery_oid:
            oids.append(rule.definition.recovery_oid)
        events, hidden = await trap_engine.saved_traps(ctx.db, oids, since_hours=hours)
        events = _in_scope(ctx, events)
        summarised += hidden
        mine = {e.id: e for e in events if logic.matches(rule, e)}
        matched.update(mine)
        counted = [e for e in events if rule.id not in since or e.at >= since[rule.id]]
        early = len(mine) - sum(1 for e in counted if e.id in mine)
        result = logic.simulate(rule, counted)
        best = max((g.best_in_window for g in result.groups.values()), default=0)
        open_now = [
            a for a in await trap_engine.open_alarms(ctx.db, rule.id)
            if (not ctx.node_id or a.node_id == ctx.node_id)
            and (not ctx.site_id or a.detail.get("site_id") == ctx.site_id)
        ]  # fmt: skip
        d = rule.definition
        needs = (
            f"{d.count} en {logic.span(d.window_s)} por "
            + " + ".join(["equipo", *[k.name for k in d.group_by]])
            if d.mode == "count"
            else "una recepción que cumpla sus condiciones"
        )
        verdict = (
            f"ninguna incidencia alcanzó el umbral (máximo {best} de {d.needed})"
            if not result.alarms
            else f"{result.alarms} incidencia(s) alcanzaron el umbral en la ventana"
        )
        state = "activa" if enabled.get(rule.id) else "inactiva: no abre alarmas"
        before = (
            f" ({early} llegaron antes de activarla y no cuentan para abrir alarmas)"
            if early
            else ""
        )
        notes.append(
            (
                f"Regla «{rule.name}» ({state}): pide {needs}; {len(mine)} traps la cumplen"
                f"{before}, {verdict}; alarmas abiertas: {len(open_now)}.",
                f"/m/alerting/trap-rules/{rule.id}",
            )
        )
    total = len(matched) if rules else mapped
    _say(
        ctx, report, f"{total} traps recibidos de {family.label} {window} en {scope}.",
        f"{page}&oid={rules[0].trap_oid}" if rules else page, CONFIRMED,
    )  # fmt: skip
    for line, href in notes:
        _say(ctx, report, line, href)
    if mapped:
        _say(
            ctx, report,
            f"M17 registró {mapped} señales de trap de este tipo en la ventana; una señal no es "
            "por sí sola un loop confirmado.",
            "/m/alerting/loops",
        )  # fmt: skip
    per_node = Counter(e.label for e in matched.values())
    for event in sorted(matched.values(), key=lambda e: (e.at, e.id), reverse=True)[:EXAMPLES]:
        _say(
            ctx, report,
            f"Trap de {safety.clean(event.label)} a las {event.at:%Y-%m-%d %H:%M:%S} UTC "
            f"({per_node[event.label]} de ese equipo en la ventana).",
            _trap_link(event),
        )  # fmt: skip
    if summarised:
        report.missing.append(
            f"{summarised} repeticiones idénticas se guardaron resumidas, sin registro individual."
        )
    return f"{page}&oid={rules[0].trap_oid}" if rules else page


def describe(family: Family | None, hours: int, scope: str) -> str:
    kind = f"tipo {family.label}" if family else "todos los tipos"
    return f"Filtro aplicado: traps recibidos · últimas {hours} h · {kind} · {scope}"


__all__ = ["describe", "report_traps"]
