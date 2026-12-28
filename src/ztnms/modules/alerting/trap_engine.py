"""Apply the operator's trap rules to stored traps and keep their alarms (the existing alert table).

The receiver calls ``apply`` for each trap it records, in the same transaction. A record counts at
most once per rule (unique hit), a repetition of an open incident updates its alarm, a recovery
trap closes it and silence closes nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import alert_closure
from ztnms.core.alert_query import TRAP_RULE_PREFIX
from ztnms.core.logging import get_logger
from ztnms.core.models import Alert, Node, TrapRule, TrapRuleHit
from ztnms.modules.alerting import service
from ztnms.modules.alerting import trap_rules as logic

log = get_logger("ztnms.traprules")


def as_rule(row: TrapRule) -> logic.Rule:
    return logic.Rule(
        row.id, row.name, row.family, row.severity, row.trap_oid,
        logic.Definition.model_validate(row.definition),
    )  # fmt: skip


async def active_rules(db: AsyncSession) -> list[logic.Rule]:
    rows = (await db.scalars(select(TrapRule).where(TrapRule.enabled).order_by(TrapRule.id))).all()
    out = []
    for row in rows:
        try:
            out.append(as_rule(row))
        except ValidationError:  # a definition this version cannot read must not stop the rest
            log.warning("trap_rule_invalid", rule=row.id)
    return out


def watched_oids(rules: Sequence[logic.Rule]) -> set[str]:
    return {r.trap_oid for r in rules} | {
        r.definition.recovery_oid for r in rules if r.definition.recovery_oid
    }


def alert_key(rule_id: int, group: str) -> str:
    return f"{TRAP_RULE_PREFIX}{rule_id}:{group}"[:160]


async def _hit(
    db: AsyncSession, rule: logic.Rule, event: logic.Event, group: str, kind: str
) -> int | None:
    """Record that the rule considered this reception; None when it already had."""
    stmt = (
        insert(TrapRuleHit)
        .values(
            rule_id=rule.id,
            event_id=event.id,
            event_time=event.at,
            node_id=event.node_id,
            group_key=group,
            kind=kind,
        )
        .on_conflict_do_nothing(constraint="uq_trap_rule_hit_event")
        .returning(TrapRuleHit.id)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def _recover(db: AsyncSession, rule: logic.Rule, event: logic.Event) -> str | None:
    group = logic.group_of(rule, event)
    if group.missing:
        await _hit(db, rule, event, "", "incomplete")
        return None
    if await _hit(db, rule, event, group.key, "recovery") is None:
        return None
    # what had been counted before the recovery does not count towards a new incident
    await db.execute(
        update(TrapRuleHit)
        .where(
            TrapRuleHit.rule_id == rule.id,
            TrapRuleHit.group_key == group.key,
            TrapRuleHit.kind == "match",
            TrapRuleHit.alert_id.is_(None),
            TrapRuleHit.event_time <= event.at,
        )
        .values(kind="closed")
    )
    alert = await service.get_open(db, alert_key(rule.id, group.key))
    if alert is None or event.at < alert.opened_at:
        return None
    # a recovery that is applied late (a retry keeps the time of the event) must not close an
    # incident that has shown itself AGAIN after that recovery
    again = (
        await db.execute(
            select(TrapRuleHit.id)
            .where(
                TrapRuleHit.rule_id == rule.id,
                TrapRuleHit.group_key == group.key,
                TrapRuleHit.kind == "match",
                TrapRuleHit.event_time > event.at,
            )
            .limit(1)
        )
    ).first()
    if again is not None:
        return None
    detail = dict(alert.detail)
    detail["recovery_event"] = event.id
    detail["events"] = [*detail.get("events", []), event.id][-logic.MAX_EVENTS_KEPT :]
    alert.detail = detail
    await service.resolve(db, alert, by="auto", reason=alert_closure.TRAP_RECOVERY, at=event.at)
    return "resolved"


async def _match(db: AsyncSession, rule: logic.Rule, event: logic.Event) -> str | None:
    group = logic.group_of(rule, event)
    crossed = logic.below_threshold(rule, event)
    if group.missing or crossed is None:
        await _hit(db, rule, event, "", "incomplete")
        return None
    if crossed:
        await _hit(db, rule, event, group.key, "below")
        return None
    key = alert_key(rule.id, group.key)
    # one writer per incident: two receivers or a replay cannot both open it
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(key))))
    # applied after a recovery received later than it (a retransmission that completes it): it
    # belongs to what that recovery already ended
    ended = await db.scalar(
        select(TrapRuleHit.id)
        .where(
            TrapRuleHit.rule_id == rule.id,
            TrapRuleHit.group_key == group.key,
            TrapRuleHit.kind == "recovery",
            TrapRuleHit.event_time > event.at,
        )
        .limit(1)
    )
    hit = await _hit(db, rule, event, group.key, "closed" if ended else "match")
    if hit is None or ended:
        return None
    alert = await service.get_open(db, key)
    if alert is not None:
        detail = dict(alert.detail)
        detail["count"] = int(detail.get("count", 0)) + 1
        detail["last_at"] = max(str(detail.get("last_at", "")), event.at.isoformat())
        detail["events"] = [*detail.get("events", []), event.id][-logic.MAX_EVENTS_KEPT :]
        alert.detail = detail
        alert.last_seen_at = max(alert.last_seen_at, event.at)
        await db.execute(update(TrapRuleHit).where(TrapRuleHit.id == hit).values(alert_id=alert.id))
        await service.log_event(
            db,
            "trap_occurrence",
            f"Nueva ocurrencia ({detail['count']} en total)",
            alert_id=alert.id,
            node_id=alert.node_id,
            severity=alert.severity,
            payload={"event": event.id},
            at=event.at,
        )
        return "updated"
    pending = select(TrapRuleHit).where(
        TrapRuleHit.rule_id == rule.id,
        TrapRuleHit.group_key == group.key,
        TrapRuleHit.kind == "match",
        TrapRuleHit.alert_id.is_(None),
    )
    if rule.definition.mode == "count":
        pending = pending.where(
            TrapRuleHit.event_time > event.at - timedelta(seconds=rule.definition.window_s),
            TrapRuleHit.event_time <= event.at,
        )
    else:
        pending = pending.where(TrapRuleHit.id == hit)
    hits = (await db.scalars(pending.order_by(TrapRuleHit.event_time, TrapRuleHit.id))).all()
    if len(hits) < rule.definition.needed:
        return "counted"
    values = ", ".join(f"{k} {v}" for k, v in group.values.items())
    title = f"{rule.name} — {event.label}" + (f" · {values}" if values else "")
    opened = await service.open_alert(
        db, dedup_key=key, source="trap", severity=rule.severity, title=title,
        node_id=event.node_id, rule_key=f"{TRAP_RULE_PREFIX}{rule.id}", at=event.at,
        detail={
            "trap_rule_id": rule.id, "rule_name": rule.name, "family": rule.family,
            "trap_oid": rule.trap_oid, "group": group.values, "site_id": event.site_id,
            "count": len(hits), "first_at": hits[0].event_time.isoformat(),
            "last_at": event.at.isoformat(),
            "events": [h.event_id for h in hits][-logic.MAX_EVENTS_KEPT :],
            # what the rule asked for when it opened: editing the rule later does not rewrite it
            "opening": _asked(rule),
            "trigger_events": [h.event_id for h in hits][-logic.MAX_EVENTS_KEPT :],
        },
    )  # fmt: skip
    if opened is None:  # pragma: no cover - the advisory lock serialises this
        return None
    await db.execute(
        update(TrapRuleHit)
        .where(TrapRuleHit.id.in_([h.id for h in hits]))
        .values(alert_id=opened.id)
    )
    return "opened"


def _asked(rule: logic.Rule) -> dict[str, Any]:
    d = rule.definition
    return {
        "mode": d.mode,
        "needed": d.needed,
        "window_s": d.window_s,
        "threshold": d.threshold.model_dump(mode="json") if d.threshold else None,
        "keys": [k.name for k in d.group_by],
        "conditions": [logic.condition_words(c) for c in d.conditions],
    }


async def explain(db: AsyncSession, alert: Alert) -> dict[str, Any] | None:
    """Why a trap rule opened this alarm: what the rule asked for and the receptions that met it.
    None for any other alarm."""
    if not (alert.rule_key or "").startswith(TRAP_RULE_PREFIX):
        return None
    detail = alert.detail
    asked = detail.get("opening")
    events = detail.get("trigger_events")
    note = ""
    rule_id = detail.get("trap_rule_id")
    row = await db.get(TrapRule, rule_id) if isinstance(rule_id, int) else None
    if events is None:  # opened before this was kept in the alarm: its opening record has it
        found = await db.execute(
            text(
                "SELECT payload FROM alert_event WHERE alert_id = :a AND kind = 'opened' "
                "ORDER BY time, id LIMIT 1"
            ),
            {"a": alert.id},
        )
        events = ((found.scalar_one_or_none() or {}).get("events")) or []
    if asked is None and row is not None:
        try:
            asked = _asked(as_rule(row))
        except ValidationError:
            asked = None
        else:
            saved_again = row.updated_at > alert.opened_at
            note = (
                "La regla se volvió a guardar después de abrirse la alarma y no consta lo que "
                "pedía entonces: se muestra la regla actual."
                if saved_again
                else "Alarma anterior a que se guardara el umbral al abrir: se muestra la regla "
                "actual, que no se ha vuelto a guardar desde entonces."
            )
    events = [int(x) for x in events if isinstance(x, int)]
    times = (
        await db.execute(
            text(
                "SELECT min(time), max(time) FROM alert_event "
                "WHERE id = ANY(:ids) AND kind = 'trap'"
            ),
            {"ids": events},
        )
    ).one()
    total = int(detail.get("count") or len(events))
    name = str(detail.get("rule_name") or "")
    oid = str(detail.get("trap_oid") or "")
    return {
        "rule_id": rule_id if row is not None else None,
        "rule_name": name,
        "asked": asked,
        "events": events,
        "first": times[0],
        "last": times[1],
        "total": total,
        "words": logic.why_words(
            name,
            oid,
            asked,
            len(events),
            times[0],
            times[1],
            total,
            dict(detail.get("group") or {}),
        ),
        "note": note,
    }


async def apply(
    db: AsyncSession, event: logic.Event, rules: Sequence[logic.Rule] | None = None
) -> list[tuple[int, str]]:
    """Run every enabled rule on one stored trap. Returns what each one did."""
    rules = rules if rules is not None else await active_rules(db)
    done: list[tuple[int, str]] = []
    for rule in rules:
        if logic.recovers(rule, event) and (outcome := await _recover(db, rule, event)):
            done.append((rule.id, outcome))
        if logic.matches(rule, event) and (outcome := await _match(db, rule, event)):
            done.append((rule.id, outcome))
    return done


async def saved_traps(
    db: AsyncSession, oids: Sequence[str], *, since_hours: int, limit: int = 5000
) -> tuple[list[logic.Event], int]:
    """Stored traps of these types, oldest first, and how many receptions were only summarised
    (identical repeats the receiver grouped before any rule watched them)."""
    rows = (
        await db.execute(
            text(
                "SELECT e.id, e.time, e.node_id, e.payload, n.site_id, "
                "coalesce(n.display_name, n.sys_name, host(n.mgmt_ip)) AS label "
                "FROM alert_event e LEFT JOIN node n ON n.id = e.node_id "
                "WHERE e.kind = 'trap' AND e.payload->>'trap_oid' = ANY(:oids) "
                "AND e.time >= now() - make_interval(hours => :hours) "
                "ORDER BY e.time DESC, e.id DESC LIMIT :limit"
            ),
            {"oids": list(oids), "hours": since_hours, "limit": limit},
        )
    ).mappings()
    events = [
        logic.Event(
            r["id"],
            r["time"],
            r["node_id"],
            r["site_id"],
            r["payload"].get("trap_oid", ""),
            r["payload"].get("varbinds") or [],
            r["label"] or "equipo desconocido",
        )
        for r in rows
    ]
    summarised = (
        await db.execute(
            text(
                "SELECT coalesce(sum((payload->>'count')::int), 0) FROM alert_event "
                "WHERE kind = 'trap_repeat' AND payload->>'trap_oid' = ANY(:oids) "
                "AND time >= now() - make_interval(hours => :hours)"
            ),
            {"oids": list(oids), "hours": since_hours},
        )
    ).scalar_one()
    return list(reversed(events)), int(summarised)


async def retire(db: AsyncSession, rule_id: int) -> None:
    """The rule's definition changed: forget what the old one had counted and stop its open
    alarms from absorbing traps that only the new one matches. The alarms stay open, with their
    own explanation, until an operator closes them."""
    await db.execute(
        update(TrapRuleHit)
        .where(
            TrapRuleHit.rule_id == rule_id,
            TrapRuleHit.kind == "match",
            TrapRuleHit.alert_id.is_(None),
        )
        .values(kind="closed")
    )
    for alert in await open_alarms(db, rule_id):
        alert.dedup_key = f"{alert.dedup_key[:140]}~old{int(datetime.now(UTC).timestamp())}"


async def open_alarms(db: AsyncSession, rule_id: int) -> list[Alert]:
    return list(
        (
            await db.scalars(
                select(Alert)
                .where(Alert.rule_key == f"{TRAP_RULE_PREFIX}{rule_id}", Alert.state != "resolved")
                .order_by(Alert.opened_at.desc())
            )
        ).all()
    )


async def node_names(db: AsyncSession) -> list[Any]:
    return list(
        (
            await db.execute(
                select(Node.id, Node.display_name, Node.sys_name, Node.mgmt_ip)
                .where(Node.origin != "internal")
                .order_by(Node.id)
                .limit(2000)
            )
        ).all()
    )
