"""Persist L2 correlation with existing alerts and the append-only trap history."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import Alert
from ztnms.modules.alerting import loop_signals as logic
from ztnms.modules.alerting import service

PREFIX = "trap:loop:"
CONFIDENCE = {"suspected": "moderada", "confirmed": "alta"}


def key(site: int, vlan: int | None) -> str:
    return f"{PREFIX}{site}:{vlan if vlan is not None else '-'}"


async def _window(db: AsyncSession, scope: str, at: datetime) -> list[dict[str, Any]]:
    rows = await db.execute(
        text("""
            SELECT id, node_id, time, payload->'loop' AS signal
            FROM alert_event WHERE kind = 'trap' AND payload ? 'loop'
              AND time BETWEEN :start AND :end
              AND payload->'loop'->>'scope' = :scope
            ORDER BY time DESC, id DESC LIMIT :limit
        """),
        {
            "start": at - timedelta(seconds=logic.WINDOW_S),
            "end": at,
            "scope": scope,
            "limit": logic.MAX_EVIDENCE,
        },
    )
    return [{**r.signal, "id": r.id, "node": r.node_id, "at": r.time.isoformat()} for r in rows]


async def _linked(
    db: AsyncSession, nodes: set[int]
) -> dict[tuple[int, int, int, int], tuple[int, datetime]]:
    if len(nodes) < 2:
        return {}
    rows = await db.execute(
        text("""
            SELECT l.node_id, a.snmp_index, l.remote_node_id, b.snmp_index, l.id, l.last_seen_at
            FROM lldp_neighbor l
            JOIN node_component a ON a.node_id=l.node_id AND a.kind='interface' AND a.key=l.local_if
            JOIN node_component b ON b.node_id=l.remote_node_id
                AND b.kind='interface' AND b.key=l.remote_if
            WHERE l.state='active' AND l.node_id = ANY(:nodes) AND l.remote_node_id = ANY(:nodes)
            ORDER BY l.last_seen_at DESC, l.id LIMIT 128
        """),
        {"nodes": list(nodes)},
    )
    return {
        (a, int(x), b, int(y)): (id_, at) for a, x, b, y, id_, at in rows
        if x and y and x.isascii() and y.isascii() and x.isdecimal() and y.isdecimal()
    }  # fmt: skip


async def _event(
    db: AsyncSession, alert: Alert, state: str, reason: str, ids: list[int], at: datetime
) -> None:
    await service.log_event(
        db, "loop_state", f"{logic.LABELS[state]}: {reason}",
        alert_id=alert.id, node_id=alert.node_id, severity=alert.severity,
        payload={"state": state, "rule": logic.RULE, "evidence": ids}, at=at,
    )  # fmt: skip


async def feed(db: AsyncSession, *, scope: str, site: int, event_id: int, at: datetime) -> None:
    signals = await _window(db, scope, at)
    current = next((s for s in signals if s["id"] == event_id), None)
    if current is None:
        return
    candidates = (
        await db.scalars(
            select(Alert)
            .where(
                Alert.rule_key == logic.RULE,
                Alert.source == "trap",
                Alert.detail["loop_scope"].astext == scope,
            )
            .order_by(Alert.last_seen_at.desc(), Alert.id.desc())
            .limit(24)
            .with_for_update()
        )
    ).all()
    anchors = [row.detail["last_signal"] for row in candidates]
    links = await _linked(
        db, {s["node"] for s in signals + anchors if s["node"] is not None and s["ports"]}
    )
    lldp = set(links)

    def matches(candidate: Alert) -> bool:
        evidence = candidate.detail["last_signal"]
        if current["kind"] == evidence["kind"] == "stp":
            return True
        if current["partial"] and not current["ports"]:
            return False
        return logic.related(current, evidence, lldp)

    alert = next((row for row in candidates if row.state != "resolved" and matches(row)), None)
    if alert is None:
        alert = next((row for row in candidates if matches(row)), None)
    old = alert.detail if alert else {}
    if alert and at < datetime.fromisoformat(old["last_observed"]):
        return  # a delayed frame can be recorded but cannot rewind the incident
    if alert and alert.state == "resolved":
        resolved = alert.resolved_at
        if resolved is None or at < resolved:
            return
        if alert.resolved_by != "auto" or at - resolved > timedelta(seconds=logic.COOLDOWN_S):
            signals = [s for s in signals if datetime.fromisoformat(s["at"]) > resolved]
            alert, old = None, {}
    if current["kind"] == "recovery":
        if alert and alert.state != "resolved" and not current["partial"]:
            alert.detail = {
                **old,
                "loop_state": "recovering",
                "recovery": "trap explícito",
                "recovering_at": at.isoformat(),
                "last_observed": at.isoformat(),
                "last_event_id": event_id,
                "count": old["count"] + 1,
                "recovery_event": event_id,
            }
            alert.last_seen_at = at
            await _event(db, alert, "recovering", "trap explícito", [event_id], at)
        return
    # A different port, MAC or adjacency can remain an isolated signal. It must not update
    # the current incident solely because it was observed at the same site.
    relevant = [
        s
        for s in signals
        if logic.related(s, current, lldp) or s["kind"] == current["kind"] == "stp"
    ]
    state, reason, evidence = logic.classify(relevant, lldp)
    supported = event_id in evidence and state in ("suspected", "confirmed")
    if not supported:
        if alert is None or alert.state == "resolved":
            return
        if current["partial"]:
            state, reason = "insufficient", "faltan campos en una señal relacionada"
        else:
            state = old["last_adverse_state"]
            reason = old["reason"]
        evidence = old.get("evidence", [])
    elif alert and old.get("last_adverse_state") == "confirmed" and state == "suspected":
        state, reason, evidence = "confirmed", old["reason"], old["evidence"]
    if alert and alert.state == "resolved":
        alert.state, alert.resolved_at, alert.resolved_by = "active", None, None
        alert.acked_at, alert.acked_by = None, None
        await service.log_event(
            db, "loop_reopened", "Reabierto durante el cooldown",
            alert_id=alert.id, node_id=alert.node_id, severity=alert.severity, at=at,
        )  # fmt: skip
    prior = {s["id"]: s for s in old.get("signals", [])}
    cutoff = (old.get("last_observed", ""), old.get("last_event_id", 0))
    new = {
        s["id"]: s for s in relevant
        if s["kind"] != "recovery" and (s["at"], s["id"]) > cutoff
    }  # fmt: skip
    prior.update({s["id"]: s for s in relevant if s["id"] in evidence})
    prior.update(new)
    samples = sorted(prior.values(), key=lambda s: (s["at"], s["id"]))
    adverse = old.get("last_adverse_state", "suspected") if state == "insufficient" else state
    ports = {(s["node"], p) for s in samples if s["id"] in evidence for p in s["ports"]}
    observed_links = [
        {"id": id_, "at": seen.isoformat(), "a": a, "a_port": x, "b": b, "b_port": y}
        for (a, x, b, y), (id_, seen) in links.items() if (a, x) in ports and (b, y) in ports
    ]  # fmt: skip
    if not observed_links and evidence == old.get("evidence"):
        observed_links = old.get("links", [])
    detail = {
        "loop_state": state, "loop_scope": scope, "site_id": site,
        "vlan": current["vlan"], "rule": logic.RULE,
        "reason": reason, "confidence": CONFIDENCE.get(state, "insuficiente"),
        "first_observed": old.get("first_observed") or samples[0]["at"],
        "last_observed": at.isoformat(), "last_signal": current, "last_event_id": event_id,
        "last_adverse_state": adverse,
        "evidence": evidence, "count": int(old.get("count", 0)) + len(new),
        "links": observed_links,
        "signals": [s for s in samples if s["id"] in evidence]
        + [s for s in samples if s["id"] not in evidence][-(logic.MAX_EVIDENCE - len(evidence)):],
    }  # fmt: skip
    severity = (
        "critical"
        if state == "confirmed" or detail["last_adverse_state"] == "confirmed"
        else "warning"
    )
    if alert is None:
        alert = await service.open_alert(
            db, dedup_key=f"{scope}:{min(evidence)}", source="trap", severity=severity,
            title="Incidente de loop L2", node_id=current["node"],
            rule_key=logic.RULE, detail=detail, at=at,
        )  # fmt: skip
        if alert is None:
            return
    elif alert.severity != severity:
        await service.change_severity(db, alert, severity, rule_key=logic.RULE, value=None)
    alert.detail = detail
    alert.last_seen_at = at
    if state != old.get("loop_state"):
        await _event(db, alert, state, reason, evidence, at)


async def settle(db: AsyncSession, *, now: datetime, loss_at: datetime) -> None:
    due = now - timedelta(seconds=logic.SILENCE_S)
    alerts = (
        await db.scalars(
            select(Alert).where(
                Alert.rule_key == logic.RULE, Alert.source == "trap", Alert.state != "resolved",
                Alert.last_seen_at <= due, Alert.detail["loop_state"].astext != "insufficient",
            ).order_by(Alert.last_seen_at).limit(100).with_for_update(skip_locked=True)
        )
    ).all()  # fmt: skip
    for alert in alerts:
        old = alert.detail
        last = datetime.fromisoformat(old["last_observed"])
        if loss_at > last:
            alert.detail = {
                **old,
                "loop_state": "insufficient",
                "confidence": "insuficiente",
                "recovery": "hubo una interrupción o pérdida de traps durante la espera",
            }
            await _event(db, alert, "insufficient", alert.detail["recovery"], [], now)
            continue
        if old["loop_state"] != "recovering":
            alert.detail = {
                **old,
                "loop_state": "recovering",
                "recovery": "silencio observado",
                "recovering_at": now.isoformat(),
                "last_observed": old["last_observed"],
            }
            alert.last_seen_at = now
            await _event(db, alert, "recovering", "120 s sin señales relacionadas", [], now)
        elif now >= datetime.fromisoformat(old["recovering_at"]) + timedelta(
            seconds=logic.SILENCE_S
        ):
            alert.detail = {**old, "loop_state": "recovered", "recovered_at": now.isoformat()}
            await service.resolve(db, alert, by="auto", reason=old["recovery"], at=now)
            await _event(db, alert, "recovered", old["recovery"], [], now)


def timestamp(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, UTC)
