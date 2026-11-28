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

from ztnms.core.alert_rules import RANK, Current, Rule, decide
from ztnms.core.models import Alert, CatalogItem, MonitoredItem, Node
from ztnms.core.series_enums import HEALTHY
from ztnms.modules.alerting import evaluator as ev
from ztnms.modules.alerting import rules as ar
from ztnms.modules.discovery.profiles import Catalog, default_profiles_dir, load_catalog

State = Literal["ongoing", "recovered", "unknown", "closed"]
RECOVERY_REASONS = (
    ev.RECOVERED,
    ev.PORT_READ_UP,
    "llegó el trap linkUp",
    "llegó el trap de recuperación",
)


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
    return f"{value:.6g}" + (f" {_clip(unit)}" if unit else "")


async def _closing(db: AsyncSession, alert: Alert) -> dict[str, Any]:
    found = await db.execute(
        text(
            "SELECT payload FROM alert_event WHERE alert_id = :a AND kind = 'resolved' "
            "ORDER BY time DESC, id DESC LIMIT 1"
        ),
        {"a": alert.id},
    )
    return dict(found.scalar_one_or_none() or {})


async def opening_rule(db: AsyncSession, alert: Alert) -> str | None:
    """The rule that opened the alert: ``rule_key`` moves when its severity changes, while the
    thresholds the alert keeps are those of the opening."""
    found = await db.execute(
        text(
            "SELECT payload->>'rule' FROM alert_event WHERE alert_id = :a AND kind = 'opened' "
            "ORDER BY time, id LIMIT 1"
        ),
        {"a": alert.id},
    )
    return found.scalar_one_or_none() or alert.rule_key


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


async def _closed(db: AsyncSession, alert: Alert, item: CatalogItem | None) -> Condition:
    assert alert.resolved_at is not None  # noqa: S101 - the caller checked
    done = await _closing(db, alert)
    reason = _clip(done.get("reason") or "")
    when = _at(alert.resolved_at)
    if reason not in RECOVERY_REASONS:
        why = f"«{reason}»" if reason else "sin motivo registrado"
        who = "automáticamente" if alert.resolved_by == "auto" else f"por {alert.resolved_by}"
        return Condition(
            "closed",
            f"No consta que se recuperara: la alarma se cerró {who} el {when}, {why}.",
        )
    if item is None or reason != ev.RECOVERED:
        return Condition("recovered", f"Se recuperó: la alarma se cerró sola el {when} ({reason}).")
    if item.value_type in ("enum", "text"):
        seen = await _state_at(db, item.id, alert.resolved_at)
        said = f" «{_clip(seen[1])}» desde la lectura del {_at(seen[0])}" if seen else ""
        return Condition("recovered", f"Se recuperó:{said}. La alarma se cerró sola el {when}.")
    value = done.get("value")
    last = await _sample(db, item.id, alert.resolved_at, before=False)
    if not isinstance(value, int | float):
        return Condition("recovered", f"Se recuperó: la alarma se cerró sola el {when}.")
    read = f", lectura del {_at(last[0])}" if last and last[1] == float(value) else ""
    first = await _opening_value(db, alert)
    trend = None
    if first is not None:
        trend = (
            f"Abrió con {_number(first, item.unit)} el {_at(alert.opened_at)} y cerró con "
            f"{_number(float(value), item.unit)}."
        )
    said = f"Se recuperó: {_number(float(value), item.unit)}{read}."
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


def _closes_at(rules: list[Rule], rule: Rule, severity: str) -> float | None:
    """The reading that closes the alert: every rule of this side that can still hold it (its
    severity or a lower one, ``decide``) has to recover, so the strictest of their limits."""
    limits = [
        r.recover
        for r in [*rules, rule]
        if r.op == rule.op and RANK[r.severity] <= RANK[severity] and r.recover is not None
    ]
    if not limits:
        return rule.recover
    return max(limits) if rule.op == "lt" else min(limits)


def _numeric(
    item: CatalogItem, mon: MonitoredItem, rules: list[Rule], rule: Rule,
    previous: tuple[datetime, float] | None, first: float | None, alert: Alert,
) -> Condition:  # fmt: skip
    assert mon.last_value is not None  # noqa: S101 - a numeric rule fired on it
    assert mon.last_at is not None  # noqa: S101
    value, unit, low = mon.last_value, item.unit, rule.op == "lt"
    side = "baja" if low else "alta"
    if item.metric_key.endswith("_errors"):
        side = "por encima del límite"
    head = f"Sigue {side}"
    moved = "sin cambio"
    if previous is not None and value != previous[1]:
        worse = value < previous[1] if low else value > previous[1]
        head = f"Empeoró: sigue {side}" if worse else f"Mejoró, pero sigue {side}"
        moved = "empeoró" if worse else "mejoró"
    said = f"{head}: {_number(value, unit)} el {_at(mon.last_at)}."
    closes = _closes_at(rules, rule, alert.severity)
    if rule.trigger is not None and closes is not None:
        inside = value >= rule.trigger if low else value <= rule.trigger
        if inside:
            said += (
                f" Ya no cruza el límite de apertura ({_number(rule.trigger, unit)}), pero aún "
                "no cumple el de recuperación."
            )
        word = "más" if low else "menos"
        said += f" La alarma cierra con {_number(closes, unit)} o {word}."
    parts = []
    if previous is not None:
        parts.append(
            f"Frente a la lectura anterior, {moved}: {_number(previous[1], unit)} "
            f"({_at(previous[0])}) → {_number(value, unit)} ({_at(mon.last_at)})."
        )
    else:
        parts.append("No hay una lectura anterior guardada con la que comparar.")
    if first is not None:
        parts.append(f"Al abrir la alarma: {_number(first, unit)} ({_at(alert.opened_at)}).")
    return Condition("ongoing", said, " ".join(parts))


async def _of_item(db: AsyncSession, alert: Alert, now: datetime) -> Condition:
    item = await db.get(CatalogItem, alert.item_id) if alert.item_id else None
    if alert.state == "resolved" and alert.resolved_at is not None:
        return await _closed(db, alert, item)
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
    if why is not None:
        return Condition("unknown", _unreadable_words(mon, item.unit, why) + stopped)
    assert mon.last_at is not None  # noqa: S101 - readable
    profile = _profiles().get(node.profile_id or "") if node else None
    rules = ev.rules_for(
        list(_defaults()), item.metric_key, item.attrs or {},
        list(profile.alerts) if profile else [], await ev.operator_rules(db),
        item.node_id, item.id, ev.batch_of(node) if node else None,
    )  # fmt: skip
    stateful = item.value_type in ("enum", "text")
    value = None if stateful else mon.last_value
    words = mon.last_text if stateful else None
    shown = words if stateful else (None if value is None else _number(value, item.unit))
    if not rules:
        return Condition(
            "unknown",
            "No se puede juzgar: no hay una regla vigente para esta métrica, así que la alarma "
            f"no se cerrará sola. Última lectura: {_clip(shown or 'sin valor')} el "
            f"{_at(mon.last_at)}.",
        )
    found = decide(
        rules, value, words, HEALTHY.get(item.metric_key),
        Current(alert.severity, alert.rule_key), None, now.timestamp(),
    )  # fmt: skip
    if found.action == "resolve":
        return Condition(
            "recovered",
            f"Se recuperó: {_clip(shown)} el {_at(mon.last_at)}. La alarma se cierra en la "
            "próxima revisión del evaluador.",
        )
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


async def _of_link(db: AsyncSession, alert: Alert, index: str, now: datetime) -> Condition:
    found = await ev.port_reading(db, alert.node_id, index) if alert.node_id is not None else None
    base = "No consta un trap linkUp"
    if found is None:
        return Condition(
            "unknown",
            f"No se puede saber desde el {_at(alert.last_seen_at)}: {base.lower()} y el estado de "
            "este puerto no se monitorea.",
        )
    mon, item = found
    why = ev.unreadable(mon, now.timestamp())
    if why is not None or mon.last_at is None or mon.last_at <= alert.last_seen_at:
        read = (
            _unreadable_words(mon, item.unit, why)
            if why is not None
            else f"No se puede saber desde el {_at(alert.last_seen_at)}: no hay una lectura del "
            "puerto posterior al último linkDown."
        )
        return Condition("unknown", f"{read} {base}.")
    if mon.last_text in HEALTHY[ev.LINK_METRIC]:
        return Condition(
            "recovered",
            f"Se recuperó: la lectura SNMP del {_at(mon.last_at)} muestra el puerto "
            f"«{_clip(mon.last_text)}». La alarma se cierra en la próxima revisión del evaluador.",
        )
    return Condition(
        "ongoing",
        f"Sigue «{_clip(mon.last_text or mon.last_value)}»: lectura del puerto del "
        f"{_at(mon.last_at)}. {base}.",
    )


async def assess(db: AsyncSession, alert: Alert, now: datetime) -> Condition | None:
    """The condition behind a metric rule alert or a linkDown trap alert. None for the families
    that are judged elsewhere (operator trap rules, loops, node answers, system notices)."""
    index = ev.link_trap_index(alert)
    if index is not None:
        if alert.state == "resolved" and alert.resolved_at is not None:
            return await _closed(db, alert, None)
        return await _of_link(db, alert, index, now)
    if alert.source == "rule" and alert.item_id is not None:
        return await _of_item(db, alert, now)
    return None


async def of_closed(db: AsyncSession, alert: Alert) -> Condition:
    """How a resolved alert with no catalog item ended, from its history."""
    return await _closed(db, alert, None)


__all__ = ["Condition", "assess", "of_closed", "opening_rule"]
