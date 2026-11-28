"""The short answer to «¿Qué pasó?» that comes with the alarm picked on the home page.

Built by the server from what zt-nms saved, when the chat of that alarm is drawn: no model, no
document search and nothing sent to a device, so it is there with the model switched off. It keeps
apart two things an open alarm does not join by itself: that it waits for attention, and that what
opened it is still happening.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ztnms.core.models import Alert, TrapRule
from ztnms.modules.ai import diagnosis, reach, safety, tools
from ztnms.modules.ai.model import FRESH_S
from ztnms.modules.alerting import condition, evaluator, trap_engine, trap_rules, trap_view


@dataclass(frozen=True, slots=True)
class Line:
    key: str  # what | opened | last | now | trend | care
    label: str
    text: str


@dataclass(frozen=True, slots=True)
class Source:
    text: str
    href: str
    link: str


@dataclass(slots=True)
class Brief:
    alert_id: int
    at: datetime
    lines: list[Line] = field(default_factory=list)
    evidence: list[Source] = field(default_factory=list)
    data_key: str = ""  # an analysis made over other data than this is old

    def say(self, key: str, label: str, text: str) -> None:
        self.lines.append(Line(key, label, text))

    def back(self, text: str, href: str, link: str) -> None:
        self.evidence.append(Source(text, href, link))


def _at(at: datetime) -> str:
    return f"{at:%Y-%m-%d %H:%M:%S} UTC"


def _age(ctx: tools.Ctx, at: datetime) -> str:
    return tools.age_text(max(0, int((ctx.now - at).total_seconds())))


def _stamp(value: Any, fallback: datetime) -> datetime:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return fallback


def _place(found: diagnosis.Subject) -> str:
    if found.node is None:
        return "equipo no visible" if found.alert.node_id else "sin equipo asociado"
    return tools.node_name(found.node)


NOW = "Condición técnica"


def _name(alert: Alert) -> str:
    return safety.clean(alert.title.split(" — ")[0])[:120]


def _care(ctx: tools.Ctx, alert: Alert) -> str:
    if alert.state == "resolved" and alert.resolved_at is not None:
        who = "automáticamente" if alert.resolved_by == "auto" else f"por {alert.resolved_by}"
        return f"Alarma resuelta {who} el {_at(alert.resolved_at)}."
    who = f"reconocida por {alert.acked_by}" if alert.acked_by else "pendiente, sin responsable"
    return f"Alarma abierta ({_age(ctx, alert.opened_at)}), {who}."


# --- an alarm opened by traps ------------------------------------------------------------------


def _asked_words(asked: dict[str, Any]) -> str:
    keys = [safety.clean(str(k)) for k in asked.get("keys") or []]
    same = ""
    if keys:
        same = " y ".join([", ".join(keys[:-1]), keys[-1]] if len(keys) > 1 else keys)
        same = f" con la misma {same}" if len(keys) == 1 else f" con los mismos valores de {same}"
    if asked.get("mode") == "count":
        said = f"{asked['needed']} traps en {trap_rules.span(int(asked['window_s']))}"
        said += f" del mismo equipo{same}"
    elif asked.get("mode") == "value" and asked.get("threshold"):
        t = asked["threshold"]
        said = f"un trap con {t['oid']} {trap_rules.OP_WORDS[t['op']]} {t['value']:g}"
    else:
        said = "una sola recepción"
    if asked.get("conditions"):
        said += " (" + "; ".join(asked["conditions"]) + ")"
    return safety.clean(said)


def _counted(why: dict[str, Any]) -> str:
    n, first, last = len(why["events"]), why["first"], why["last"]
    if not n or first is None or last is None:
        return "Las recepciones que la abrieron ya no están en la retención."
    if n == 1:
        return f"La abrió la recepción de {_at(first)}."
    seconds = int((last - first).total_seconds())
    took = f"{seconds} s" if seconds < 120 else f"{seconds // 60} min"
    return f"Se abrió con {n} traps en {took} ({first:%H:%M:%S} a {last:%H:%M:%S} UTC del " + (
        f"{first:%Y-%m-%d})."
    )


async def _from_traps(ctx: tools.Ctx, brief: Brief, found: diagnosis.Subject) -> None:
    alert = found.alert
    detail = alert.detail
    allowed = tools.denial(ctx, "traps") is None
    why = await trap_engine.explain(ctx.db, alert) if allowed else None
    values = dict(detail.get("group") or {})
    # the order the rule groups by («VLAN, MAC»): the stored object does not keep one
    asked_keys = ((why or {}).get("asked") or {}).get("keys") or []
    order = [k for k in asked_keys if k in values] + [k for k in values if k not in asked_keys]
    group = ", ".join(f"{safety.clean(str(k))} {safety.clean(str(values[k]))[:80]}" for k in order)
    what = f"{_name(alert)} en {_place(found)}"
    link = evaluator.link_trap_index(alert) is not None
    if link and detail.get("interface"):
        what += f", interfaz {safety.clean(str(detail['interface']))}"
    brief.say("what", "Qué", what + (f": {group}." if group else "."))
    row = None
    if why and why["rule_id"]:
        row = await ctx.db.get(TrapRule, why["rule_id"])
    if why is None and link:
        brief.say(
            "opened",
            "Por qué se abrió",
            f"El {_at(alert.opened_at)} llegó un trap linkDown del equipo; esta alarma no usa un "
            "umbral.",
        )
    elif why is None:
        said = (
            "su rol no permite ver los traps ni la regla."
            if not allowed
            else f"traps recibidos (regla {alert.rule_key or 'no registrada'}); la alarma no "
            "guarda un umbral."
        )
        brief.say("opened", "Por qué se abrió", said[0].upper() + said[1:])
    else:
        name = safety.clean(why["rule_name"])
        asked = why["asked"]
        if asked is None:
            said = f"Regla «{name}»: no consta qué pedía. "
        elif detail.get("opening") is not None:
            said = f"La regla «{name}» pide {_asked_words(asked)}. "
        else:  # the alarm does not keep it: say whose threshold this is
            said = (
                f"No quedó guardado el umbral que se aplicó; la regla actual «{name}» pide "
                f"{_asked_words(asked)}. "
            )
        brief.say("opened", "Por qué se abrió", said + _counted(why))
    last = _stamp(detail.get("last_at"), alert.last_seen_at)
    total = int(detail.get("count") or 0)
    counted = f" {total} recepciones contadas en total." if total > 1 else ""
    brief.say("last", "Última recepción", f"{_at(last)} ({_age(ctx, last)}).{counted}")
    if alert.state == "resolved":
        judged = await condition.assess(ctx.db, alert, ctx.now)
        if judged is not None:  # a linkDown alert
            said = judged.now
        elif detail.get("recovery_event"):
            said = (
                f"Se recuperó: llegó el trap de recuperación y la alarma se cerró el "
                f"{_at(alert.resolved_at or alert.last_seen_at)}. No es una consulta al equipo en "
                "este momento."
            )
        else:
            said = (await condition.of_closed(ctx.db, alert)).now
        brief.say("now", NOW, said)
    else:
        recent = (ctx.now - last).total_seconds() <= FRESH_S
        said = (
            "No se puede asegurar. La última recepción es reciente, pero por sí sola no demuestra "
            "que siga en este momento."
            if recent
            else "No se puede saber con lo guardado: no consta ninguna recepción posterior contada "
            "ni un trap de recuperación. Que la alarma siga abierta no significa que continúe, y "
            "el silencio no demuestra que terminó."
        )
        if why and why["rule_id"] is None and alert.rule_key and "traprule" in alert.rule_key:
            said += " La regla ya no existe: la alarma solo se cierra a mano."
        elif row is not None and not row.enabled:
            said += " La regla está desactivada: las recepciones nuevas no se suman a esta alarma."
        elif row is not None and not (row.definition or {}).get("recovery_oid"):
            said += " La regla no define un trap de recuperación."
        judged = await condition.assess(ctx.db, alert, ctx.now)
        brief.say("now", NOW, judged.now if judged is not None else said)
    brief.say("care", "Atención", _care(ctx, alert))
    if why:
        await _trap_evidence(ctx, brief, found, why)


async def _trap_evidence(
    ctx: tools.Ctx, brief: Brief, found: diagnosis.Subject, why: dict[str, Any]
) -> None:
    alert = found.alert
    if why["rule_id"]:
        name = safety.clean(why["rule_name"])
        brief.back(
            safety.clean(why["words"] + (f" {why['note']}" if why["note"] else "")),
            f"/m/alerting/trap-rules/{why['rule_id']}",
            f"Abrir la regla «{name}»",
        )
    stored = [v for k in ("events", "evidence") for v in (alert.detail.get(k) or [])
              if isinstance(v, int)]  # fmt: skip
    ids = list(dict.fromkeys([*why["events"][-diagnosis.TRAPS_SHOWN :], *stored[-1:]]))
    rows = await diagnosis.stored_traps(ctx, ids)
    meanings = await trap_view.interpret(ctx.db, [r.payload or {} for r in rows])
    for trap, meaning in zip(rows, meanings, strict=True):
        part = "contó para abrirla" if trap.id in why["events"] else "posterior a la apertura"
        line = f"{_at(trap.time)}, {part}: {meaning.short(_place(found))}."
        brief.back(safety.clean(line)[:300], diagnosis.trap_href(trap), "Trap recibido")
    if meanings and "mibdb" in ctx.modules and ctx.can("mibdb.view") and meanings[-1].symbol:
        said = f"{meanings[-1].symbol}: {meanings[-1].description or 'sin descripción en la MIB.'}"
        brief.back(safety.clean(said)[:400], meanings[-1].href, "Definición en la MIB")


# --- an alarm opened by a metric or availability rule ------------------------------------------


async def _from_rule(ctx: tools.Ctx, brief: Brief, found: diagnosis.Subject) -> None:
    alert, detail = found.alert, found.alert.detail
    what = f"{_name(alert)} en {_place(found)}"
    if found.component is not None:
        what += f", interfaz {safety.clean(found.component.key)}"
    brief.say("what", "Qué", what + ".")
    opened_by = await condition.opening_rule(ctx.db, alert)
    said = f"El {_at(alert.opened_at)}, por la regla {opened_by or 'no registrada'}"
    if detail.get("trigger") is not None:
        unit = f" {safety.clean(str(detail['unit']))}" if detail.get("unit") else ""
        trigger, recover = detail["trigger"], detail.get("recover")
        said += f" (esa regla abre en {trigger}{unit} y se suelta en {recover}{unit})."
    else:
        said += ". La alarma no guarda el umbral que se cruzó."
    if alert.rule_key and alert.rule_key != opened_by:
        said += f" Ahora la sostiene la regla {alert.rule_key}."
    brief.say("opened", "Por qué se abrió", said)
    readings = await diagnosis.readings(ctx, found)
    data = f"/inventory/nodes/{found.node.id}/data" if found.node else ""
    main = readings[0] if readings else None
    if main is not None:
        _, name, item, mon = main
        if mon is None or mon.last_at is None:
            brief.say("last", "Última lectura", f"No hay ninguna lectura guardada de {name}.")
        else:
            others = [
                f"{other} {diagnosis.value_words(m, i.unit)}"
                + ("" if m.last_at == mon.last_at else f" ({_at(m.last_at)})")
                for _, other, i, m in readings[1:]
                if m is not None and m.last_at is not None
            ]
            line = (
                f"{name[:1].upper()}{name[1:]} {diagnosis.value_words(mon, item.unit)}, "
                f"{_at(mon.last_at)} "
                f"({_age(ctx, mon.last_at)})."
            )
            if others:
                line += f" En el mismo puerto: {'; '.join(others)}."
            brief.say("last", "Última lectura", line)
    else:
        line = (
            f"{_at(alert.last_seen_at)} ({_age(ctx, alert.last_seen_at)}). No es una consulta al "
            "equipo, y no hay una medición asociada a esta alarma."
        )
        brief.say("updated", "Última actualización de la alarma", line)
    judged = await condition.assess(ctx.db, alert, ctx.now)
    if judged is not None:
        brief.say("now", NOW, judged.now)
        if judged.trend:
            brief.say("trend", "Tendencia", judged.trend)
    elif alert.state == "resolved":
        brief.say("now", NOW, (await condition.of_closed(ctx.db, alert)).now)
    elif alert.source == "system":
        brief.say(
            "now",
            NOW,
            "No se puede saber con lo guardado. Esta alarma se cierra cuando una administración "
            "acepta la clave SSH nueva, o a mano.",
        )
    else:
        brief.say(
            "now",
            NOW,
            "No se puede saber: no hay una medición asociada. Que la alarma siga abierta no "
            "demuestra que la condición continúe.",
        )
    brief.say("care", "Atención", _care(ctx, alert))
    for _, name, item, mon in readings:
        if mon is not None and mon.last_at is not None:
            brief.back(
                f"{name}: {diagnosis.value_words(mon, item.unit)}, {_at(mon.last_at)}.",
                data,
                "Datos del equipo",
            )


# --- a node that stopped answering --------------------------------------------------------------


async def _from_silence(ctx: tools.Ctx, brief: Brief, found: diagnosis.Subject) -> None:
    alert, node = found.alert, found.node
    brief.say("what", "Qué", f"{_name(alert)} en {_place(found)}.")
    brief.say(
        "opened",
        "Apertura de la alarma",
        f"{_at(alert.opened_at)} ({_age(ctx, alert.opened_at)}), por la regla "
        f"{alert.rule_key or 'no registrada'} {diagnosis.node_state_words(alert)}.",
    )
    brief.say(
        "updated",
        "Última actualización de la alarma",
        f"{_at(alert.last_seen_at)} ({_age(ctx, alert.last_seen_at)}). La pone el evaluador al "
        "revisar lo guardado; no es una consulta al equipo.",
    )
    if node is None:
        brief.say("poll", "Sondeo", "El inventario del equipo no está disponible.")
        brief.say("now", NOW, "No se puede saber con lo que se puede consultar.")
        brief.say("care", "Atención", _care(ctx, alert))
        return
    seen = await reach.of_node(ctx, node, traps=False)
    failed = reach.poll_words(ctx, seen.failed) if seen.failed else reach.no_failure_words(seen)
    brief.say("poll", "Último sondeo fallido", failed)
    ok = reach.poll_words(ctx, seen.ok) if seen.ok else reach.no_ok_words(seen)
    brief.say("ok", "Última lectura exitosa", ok)
    if alert.state == "resolved":
        said = (await condition.of_closed(ctx.db, alert)).now
    else:
        said = reach.condition_words(ctx, node, alert, seen)
    brief.say("now", NOW, said)
    brief.say("care", "Atención", _care(ctx, alert))
    data = f"/inventory/nodes/{node.id}/data"
    for label, poll in (("Intento fallido", seen.failed), ("Lectura exitosa", seen.ok)):
        if poll is not None:
            brief.back(f"{label}: {reach.poll_words(ctx, poll)}", data, "Datos del equipo")
    for poll in seen.others:
        brief.back(f"Otro intento fallido: {reach.poll_words(ctx, poll)}", data, "Datos del equipo")


async def of_alert(ctx: tools.Ctx, alert: Alert) -> Brief:
    """The caller has already checked that this user may read alerts."""
    found = await diagnosis.subject(ctx, alert)
    brief = Brief(alert.id, ctx.now)
    brief.back(
        f"Alerta #{alert.id} «{safety.clean(alert.title)}», abierta el {_at(alert.opened_at)}.",
        f"/m/alerting/alert/{alert.id}",
        f"Registro de la alerta #{alert.id}",
    )
    brief.data_key = await diagnosis.data_key(ctx, found)
    if alert.source == "trap":
        await _from_traps(ctx, brief, found)
    elif reach.is_node_alarm(alert):
        await _from_silence(ctx, brief, found)
    else:
        await _from_rule(ctx, brief, found)
    return brief


__all__ = ["Brief", "Line", "Source", "of_alert"]
