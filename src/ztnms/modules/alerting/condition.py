"""What the saved data says about an alert's technical condition, judged with the evaluator's own
criteria (ADR-090). The home page and the chat show it; whether somebody attends the alert is a
different question that they answer apart. Read only: nothing is written or asked to a device.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Literal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import alert_closure
from ztnms.core.alert_rules import Current, Rule, decide
from ztnms.core.models import Alert, CatalogItem, MonitoredItem, Node
from ztnms.core.series_enums import HEALTHY
from ztnms.i18n import translate_text as _t
from ztnms.modules.alerting import evaluator as ev
from ztnms.modules.alerting import holding, link_port
from ztnms.modules.alerting import rules as ar
from ztnms.modules.alerting.service import opening_rule
from ztnms.modules.discovery.profiles import Catalog, default_profiles_dir, load_catalog

State = Literal["ongoing", "recovered", "notified", "unknown", "closed"]


@dataclass(frozen=True, slots=True)
class Condition:
    state: State
    now: str  # starts with the answer: «sigue baja», «se recuperó», «no se puede saber»…
    trend: str | None = None


@lru_cache(maxsize=1)
def _defaults() -> tuple[Any, ...]:
    return tuple(ar.load_defaults())


@lru_cache(maxsize=1)
def _profiles() -> Catalog:
    return load_catalog(default_profiles_dir())


def _at(at: datetime) -> str:
    return f"{at:%Y-%m-%d %H:%M:%S} UTC"


def _clip(value: object) -> str:
    return " ".join(str(value).split())[:120]


def _number(value: float, unit: str | None) -> str:
    """As an operator writes it: a real minus sign and a decimal comma."""
    figure = f"{value:.6g}".replace("-", "\N{MINUS SIGN}").replace(".", ",")
    return figure + (f" {_clip(unit)}" if unit else "")


# what a reading is called in a sentence; anything else is just «la lectura»
SUBJECTS = {
    "optic.rx_power": "RX",
    "optic.tx_power": "TX",
    "radio.rx_power": "RX de radio",
    "cpu.usage": "CPU",
    "mem.usage": "Memoria",
    "sensor.temperature": "Temperatura",
    "optic.temperature": "Temperatura del transceptor",
}
SEVERITY_WORDS = {"critical": "crítica", "warning": "en aviso", "info": "informativa"}


def _subject(item: CatalogItem) -> str:
    return SUBJECTS.get(item.metric_key, "La lectura")


def _severity(alert: Alert) -> str:
    return f"Alarma {SEVERITY_WORDS.get(alert.severity, alert.severity)}."


def _missing(value: float, closes: float, low: bool, unit: str | None) -> tuple[str, str]:
    """(«Faltan» | «Falta», «0,5 dB»): the distance from a reading to the closing limit."""
    distance = round(closes - value if low else value - closes, 2)
    # two levels in dBm are apart by dB
    unit = "dB" if unit == "dBm" else unit
    return ("Falta" if distance == 1 else "Faltan"), _number(distance, unit)


async def _closing(db: AsyncSession, alert: Alert) -> dict[str, Any]:
    found = await db.execute(
        text(
            "SELECT payload FROM alert_event WHERE alert_id = :a AND kind = 'resolved' "
            "ORDER BY time DESC, id DESC LIMIT 1"
        ),
        {"a": alert.id},
    )
    return dict(found.scalar_one_or_none() or {})


async def _opening_value(db: AsyncSession, alert: Alert) -> float | None:
    found = await db.execute(
        text(
            "SELECT payload->'value' FROM alert_event WHERE alert_id = :a AND kind = 'opened' "
            "ORDER BY time, id LIMIT 1"
        ),
        {"a": alert.id},
    )
    value = found.scalar_one_or_none()
    return float(value) if isinstance(value, int | float) else None


async def _sample(
    db: AsyncSession, item_id: int, at: datetime, *, before: bool
) -> tuple[datetime, float] | None:
    sql = "SELECT time, value FROM sample WHERE item_id = :i AND time {} :t " \
          "ORDER BY time DESC LIMIT 1"  # fmt: skip
    row = (
        await db.execute(text(sql.format("<" if before else "<=")), {"i": item_id, "t": at})
    ).first()
    return (row.time, float(row.value)) if row else None


async def _state_at(db: AsyncSession, item_id: int, at: datetime) -> tuple[datetime, str] | None:
    row = (
        await db.execute(
            text(
                "SELECT time, value_text FROM sample_status WHERE item_id = :i AND time <= :t "
                "ORDER BY time DESC LIMIT 1"
            ),
            {"i": item_id, "t": at},
        )
    ).first()
    return (row.time, row.value_text) if row else None


async def _later_reading(db: AsyncSession, alert: Alert) -> str:
    """For a linkUp: whether a reading asked after it confirms what the device notified."""
    assert alert.resolved_at is not None  # noqa: S101 - the caller checked
    port = await link_port.of_alert(db, alert)
    mon = port.reading[0] if port.reading else None
    if mon is None or mon.last_at is None or mon.last_at <= alert.resolved_at or mon.last_error:
        why = f" ({port.problem})" if port.problem else ""
        return f"No consta una lectura posterior del puerto que lo confirme{why}."
    state = _clip(mon.last_text or mon.last_value)
    if mon.last_text in HEALTHY[link_port.METRIC]:
        return f"Una lectura posterior lo confirma: puerto «{state}», {_at(mon.last_at)}."
    return f"La lectura posterior no lo confirma: puerto «{state}», {_at(mon.last_at)}."


async def _closed(db: AsyncSession, alert: Alert, item: CatalogItem | None) -> Condition:
    assert alert.resolved_at is not None  # noqa: S101 - the caller checked
    done = await _closing(db, alert)
    reason = " ".join(str(done.get("reason") or "").split())  # whole: it is what was done
    when = _at(alert.resolved_at)
    how = alert_closure.kind(reason, alert.resolved_by)
    if how == "manual":
        why = f" («{reason}»)" if reason else ""
        return Condition(
            "closed",
            f"Cerrada a mano por {alert.resolved_by} el {when}{why}; no es una recuperación "
            "confirmada.",
        )
    if how == "notified":
        link = link_port.trap_index(alert) is not None
        told = (
            "El equipo notificó que el enlace volvió"
            if link
            else "El equipo notificó la recuperación"
        )
        check = (
            await _later_reading(db, alert) if link else "Ninguna lectura de zt-nms lo confirma."
        )
        return Condition("notified", f"{told} ({reason}); la alarma se cerró el {when}. {check}")
    value = done.get("value")
    if how == "config":
        read = ""
        if (
            item is not None
            and isinstance(value, int | float)
            and item.value_type
            not in (
                "enum",
                "text",
            )
        ):
            read = f" Última lectura al cerrar: {_number(float(value), item.unit)}."
        return Condition(
            "closed",
            f"Cerrada sin recuperación confirmada, el {when}: {reason.rstrip('.')}.{read}",
        )
    if how == "other":
        why = f"«{_t(reason)}»" if reason else "sin motivo registrado"
        return Condition(
            "closed",
            f"Cerrada automáticamente el {when} ({why}); no consta una recuperación confirmada "
            "por sondeo.",
        )
    head = "Recuperación confirmada por sondeo"
    if proof_of_work := alert.detail.get("work_recovery"):  # the collection resumed (ADR-093)
        return Condition("recovered", f"{head}: {proof_of_work} La alarma se cerró sola el {when}.")
    if (proof := alert.detail.get("confirmed_by")) is not None:  # a linkDown closed by a reading
        asked = _at(datetime.fromisoformat(proof["read_at"]))
        fell = _at(datetime.fromisoformat(proof["down_at"]))
        return Condition(
            "recovered",
            f"{head}: puerto «{_clip(proof['state'])}» en la consulta iniciada el {asked}, "
            f"posterior al linkDown del {fell}. La alarma se cerró sola el {when}.",
        )
    if item is None:
        return Condition("recovered", f"{head}; la alarma se cerró sola el {when}.")
    if item.value_type in ("enum", "text"):
        seen = await _state_at(db, item.id, alert.resolved_at)
        said = f": «{_clip(seen[1])}» desde la lectura del {_at(seen[0])}" if seen else ""
        return Condition("recovered", f"{head}{said}. La alarma se cerró sola el {when}.")
    last = await _sample(db, item.id, alert.resolved_at, before=False)
    if not isinstance(value, int | float):
        return Condition("recovered", f"{head}; la alarma se cerró sola el {when}.")
    read = f", lectura del {_at(last[0])}" if last and last[1] == float(value) else ""
    first = await _opening_value(db, alert)
    trend = None
    if first is not None:
        trend = (
            f"Abrió con {_number(first, item.unit)} el {_at(alert.opened_at)} y cerró con "
            f"{_number(float(value), item.unit)}."
        )
    said = f"{head}: {_subject(item)} {_number(float(value), item.unit)}{read}."
    return Condition("recovered", f"{said} La alarma se cerró sola el {when}.", trend)


def _unreadable_words(mon: MonitoredItem, unit: str | None, why: str) -> str:
    if why == "never" or mon.last_at is None:
        said = "No se puede saber: no hay ninguna lectura guardada de este ítem."
    else:
        value = mon.last_text
        if value is None and mon.last_value is not None:
            value = _number(mon.last_value, unit)
        said = (
            f"No se puede saber desde el {_at(mon.last_at)}: no hay una lectura reciente que sirva "
            f"para evaluar. La última válida es {_clip(value or 'sin valor')}."
        )
    if mon.last_error and mon.last_polled_at is not None:
        error = _clip(mon.last_error).rstrip(".")
        said += f" La consulta del {_at(mon.last_polled_at)} falló: {error}."
    return said


def _stopped_words(item: CatalogItem, mon: MonitoredItem | None, node: Node | None) -> str:
    said = ""
    if item.gone_at is not None:
        said += f" El equipo dejó de exponer el ítem el {_at(item.gone_at)}."
    if mon is None:
        said += " El ítem ya no está en el monitoreo; no consta desde cuándo."
    elif not mon.enabled:
        said += " El ítem está desactivado: no llegarán lecturas nuevas; no consta desde cuándo."
    if node is not None and node.mon_status == "unmonitored":
        why = _clip(node.mon_detail or "sin motivo registrado")
        said += f" El nodo figura sin monitorear ({why})."
    return said


def _closes(rules: list[Rule], rule: Rule, severity: str) -> float | None:
    """The reading that closes the alert under the rules in force."""
    return holding.closes_at(holding.snapshot(rules, rule, severity))


def _announced(reason: str) -> str:
    return (
        f"El evaluador cerrará la alarma en su próxima revisión como «{reason}», sin que conste "
        "una recuperación."
    )


async def _of_node(db: AsyncSession, alert: Alert) -> Condition | None:
    """A «node without answer» alarm whose rules are gone: the evaluator closes it in its next
    pass. None otherwise (``ai.reach`` says what the saved polls show)."""
    node = await db.get(Node, alert.node_id) if alert.node_id else None
    if node is None or node.mon_status == "unmonitored":
        return None  # the evaluator does not review it
    operator = await ev.operator_rules(db)
    rules = ev.rules_for(
        list(_defaults()), "node.status", {}, [], operator, node.id, 0, ev.batch_of(node)
    )
    if rules:
        return None
    held = alert.detail.get("holding") or holding.inferred(
        alert, rules, await opening_rule(db, alert)
    )
    answered = ev.answered_since(node, alert.opened_at)
    reason = ev.closing_reason(
        held, rules, operator, "node.status", None, "up" if answered else "snmp_silent", True
    )
    if reason == alert_closure.RECOVERED and node.mon_last_ok_at is not None:
        return Condition(
            "recovered",
            "Ya no hay una regla vigente, pero la consulta de estado del "
            f"{_at(node.mon_last_ok_at)} obtuvo respuesta. El evaluador cerrará la alarma en su "
            "próxima revisión como recuperación confirmada por sondeo.",
        )
    return Condition(
        "unknown", f"Ya no hay una regla vigente para esta alarma. {_announced(reason)}"
    )


def _numeric(
    item: CatalogItem, mon: MonitoredItem, rules: list[Rule], rule: Rule,
    previous: tuple[datetime, float] | None, first: float | None, alert: Alert,
) -> Condition:  # fmt: skip
    assert mon.last_value is not None  # noqa: S101 - a numeric rule fired on it
    assert mon.last_at is not None  # noqa: S101
    value, unit, low = mon.last_value, item.unit, rule.op == "lt"
    moved = "sin cambio"
    if previous is not None and value != previous[1]:
        worse = value < previous[1] if low else value > previous[1]
        moved = "empeoró" if worse else "mejoró"
    now = _number(value, unit)
    head = f"sigue en {now}" if moved == "sin cambio" else f"{moved} a {now}"
    said = f"{_subject(item)} {head}. {_severity(alert)}"
    closes = _closes(rules, rule, alert.severity)
    if closes is None:
        said += " No consta el límite de cierre."
    else:
        verb, distance = _missing(value, closes, low, unit)
        said += f" {verb} {distance} para alcanzar el cierre en {_number(closes, unit)}."
    said += f" Lectura del {_at(mon.last_at)}."
    parts = []
    if previous is not None:
        parts.append(
            f"Frente a la lectura anterior, {moved}: {_number(previous[1], unit)} "
            f"({_at(previous[0])}) → {now} ({_at(mon.last_at)})."
        )
    else:
        parts.append("No hay una lectura anterior guardada con la que comparar.")
    if first is not None:
        parts.append(f"Al abrir la alarma: {_number(first, unit)} ({_at(alert.opened_at)}).")
    return Condition("ongoing", said, " ".join(parts))


async def _of_item(db: AsyncSession, alert: Alert, now: datetime) -> Condition:
    item = await db.get(CatalogItem, alert.item_id) if alert.item_id else None
    if item is None:
        return Condition(
            "unknown",
            "No se puede saber: el ítem de esta alarma ya no existe en el catálogo.",
        )
    mon = await db.scalar(select(MonitoredItem).where(MonitoredItem.catalog_item_id == item.id))
    node = await db.get(Node, item.node_id)
    stopped = _stopped_words(item, mon, node)
    watched = mon is not None and mon.enabled and item.gone_at is None
    why = "never" if mon is None else ev.unreadable(mon, now.timestamp())
    if alert.dedup_key != ev.item_key(item.id, item.metric_key):
        said = (
            _unreadable_words(mon, item.unit, why or "stale") if mon is not None
            else "No se puede saber: no hay ninguna lectura guardada de este ítem."
        )  # fmt: skip
        return Condition(
            "unknown",
            f"{said}{stopped} Además, el evaluador no revisa esta alarma: no la abrió él (su clave "
            "no es la del ítem), así que no se cerrará sola.",
        )
    if not watched:
        said = _unreadable_words(mon, item.unit, why or "stale") if mon is not None else (
            "No se puede saber: no hay ninguna lectura guardada de este ítem."
        )  # fmt: skip
        return Condition(
            "unknown",
            f"{said}{stopped} El evaluador cerrará la alarma en su próxima revisión porque el "
            "ítem ya no se monitorea, sin que conste una recuperación.",
        )
    assert mon is not None  # noqa: S101 - watched
    profile = _profiles().get(node.profile_id or "") if node else None
    operator = await ev.operator_rules(db)
    rules = ev.rules_for(
        list(_defaults()), item.metric_key, item.attrs or {},
        list(profile.alerts) if profile else [], operator,
        item.node_id, item.id, ev.batch_of(node) if node else None,
    )  # fmt: skip
    stateful = item.value_type in ("enum", "text")
    value = None if stateful else mon.last_value
    words = mon.last_text if stateful else None
    shown = words if stateful else (None if value is None else _number(value, item.unit))
    held = alert.detail.get("holding") or holding.inferred(
        alert, rules, await opening_rule(db, alert)
    )
    done = holding.changes(held, rules, operator, item.metric_key) if held else []

    def written() -> str:  # what the evaluator is going to write, decided by its own function
        return ev.closing_reason(
            held, rules, operator, item.metric_key, value, words,
            why is None and mon.last_at is not None,
        )  # fmt: skip

    if not rules:
        reason = written()
        if reason == alert_closure.RECOVERED and mon.last_at is not None:
            what = "; ".join(done) or "ya no hay una regla vigente para esta alarma"
            return Condition(
                "recovered",
                f"La configuración cambió ({what}), pero la lectura del {_at(mon.last_at)} "
                f"({_clip(shown)}) cumple el criterio que sostenía la alarma. El evaluador la "
                "cerrará en su próxima revisión como recuperación confirmada por sondeo.",
            )
        said = (
            f"La configuración cambió ({'; '.join(done)}) y no consta una lectura válida que "
            "cumpla el criterio anterior."
            if done
            else "Ya no hay una regla vigente para esta alarma."
        )
        return Condition("unknown", f"{said} {_announced(reason)}")
    if why is not None:
        said = f"{_unreadable_words(mon, item.unit, why)}{stopped} {_severity(alert)}"
        side = next((r for r in rules if r.key == alert.rule_key), None)
        closes = _closes(rules, side, alert.severity) if side else None
        if mon.last_value is not None and mon.last_text is None and side and closes is not None:
            low = side.op == "lt"
            short = mon.last_value < closes if low else mon.last_value > closes
            if short:
                verb, distance = _missing(mon.last_value, closes, low, item.unit)
                said += (
                    f" Con esa última lectura {'faltaba' if verb == 'Falta' else 'faltaban'} "
                    f"{distance} para el "
                    f"cierre en {_number(closes, item.unit)}."
                )
        return Condition("unknown", said)
    assert mon.last_at is not None  # noqa: S101 - readable
    found = decide(
        rules, value, words, HEALTHY.get(item.metric_key),
        Current(alert.severity, alert.rule_key, held["op"] if held else None), None,
        now.timestamp(),
    )  # fmt: skip
    if found.action == "resolve":
        if held and holding.meets(held, value, words, HEALTHY.get(item.metric_key)):
            limit = holding.closes_at(held)
            to = f" en {_number(limit, item.unit)}" if limit is not None and not stateful else ""
            return Condition(
                "recovered",
                f"La lectura del {_at(mon.last_at)} ({_clip(shown)}) cumple el criterio de "
                f"cierre{to}. {_severity(alert)} El evaluador la confirmará y cerrará la alarma "
                "en su próxima revisión.",
            )
        reading = f"la lectura {_clip(shown)} del {_at(mon.last_at)}"
        said = (
            f"La configuración cambió ({'; '.join(done)}) y {reading} no cumple el criterio "
            "anterior."
            if done
            else f"Las reglas vigentes ya no sostienen la alarma con {reading}, pero no consta "
            "que esa lectura sea una recuperación."
        )
        return Condition("unknown", f"{said} {_announced(written())}")
    if found.rule is None:
        return Condition(
            "unknown", f"No se puede saber desde el {_at(mon.last_at)}: la lectura no trae valor."
        )
    if stateful:
        return Condition(
            "ongoing",
            f"Sigue «{_clip(words)}»: lectura del {_at(mon.last_at)}. La alarma cierra cuando una "
            "lectura vuelva a un estado normal.",
        )
    previous = await _sample(db, item.id, mon.last_at, before=True)
    first = await _opening_value(db, alert)
    return _numeric(item, mon, rules, found.rule, previous, first, alert)


async def _of_link(db: AsyncSession, alert: Alert, now: datetime) -> Condition:
    port = await link_port.of_alert(db, alert)
    down = link_port.down_at(alert)
    base = "No consta un trap linkUp"
    if port.problem:
        way = (
            " La cierra un trap linkUp de ese ifIndex, como aviso del equipo, o un cierre a mano."
            if port.index_only
            else ""
        )
        return Condition(
            "unknown",
            f"No se puede saber desde el {_at(down)}: {port.problem}, así que ninguna lectura "
            f"cierra la alarma. {base}.{way}",
        )
    if port.reading is None:
        return Condition(
            "unknown",
            f"No se puede saber desde el {_at(down)}: {base.lower()} y el estado de este puerto "
            "no se monitorea.",
        )
    mon, item = port.reading
    why = ev.unreadable(mon, now.timestamp())
    if why is not None or mon.last_at is None or mon.last_at <= down:
        read = (
            _unreadable_words(mon, item.unit, why)
            if why is not None
            else f"No se puede saber desde el {_at(down)}: no hay una consulta del puerto "
            "iniciada después del último linkDown."
        )
        return Condition("unknown", f"{read} {base}.")
    if mon.last_text in HEALTHY[link_port.METRIC]:
        return Condition(
            "recovered",
            f"La lectura del {_at(mon.last_at)} muestra el puerto «{_clip(mon.last_text)}». El "
            "evaluador la confirmará y cerrará la alarma en su próxima revisión.",
        )
    return Condition(
        "ongoing",
        f"Sigue «{_clip(mon.last_text or mon.last_value)}»: lectura del puerto del "
        f"{_at(mon.last_at)}. {base}.",
    )


async def assess(db: AsyncSession, alert: Alert, now: datetime) -> Condition | None:
    """The condition behind an alert: how it was closed (any family), what the saved readings
    say of an open metric or linkDown alert, or the closing that awaits a node alarm without
    rules. None for the open families judged elsewhere."""
    if alert.state == "resolved" and alert.resolved_at is not None:
        return await of_closed(db, alert)
    if link_port.trap_index(alert) is not None:
        return await _of_link(db, alert, now)
    if alert.source == "rule" and alert.item_id is not None:
        return await _of_item(db, alert, now)
    if alert.source == "rule" and alert.node_id and alert.dedup_key == ev.node_key(alert.node_id):
        return await _of_node(db, alert)
    return None


async def of_closed(db: AsyncSession, alert: Alert) -> Condition:
    """How a resolved alert ended, from its history."""
    item = await db.get(CatalogItem, alert.item_id) if alert.item_id else None
    return await _closed(db, alert, item)


__all__ = ["Condition", "assess", "of_closed"]
