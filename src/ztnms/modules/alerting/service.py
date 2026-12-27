"""Alert state changes and the append-only event log (ADR-036).

Every change writes an ``alert_event`` row in the SAME transaction: the log is complete or the
change did not happen. ``alert`` holds only the current state; history is in ``alert_event``."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.alert_rules import RANK
from ztnms.core.models import Alert, AlertLabel

OPEN_STATES = ("active", "acknowledged")


class AlertError(Exception):
    """An invalid operation on an alert; the message is shown to the operator."""


async def log_event(
    db: AsyncSession,
    kind: str,
    message: str,
    *,
    alert_id: int | None = None,
    node_id: int | None = None,
    severity: str = "info",
    payload: dict[str, Any] | None = None,
    author: str | None = None,
    at: datetime | None = None,
) -> int:
    """Append one event. Never updated, never deleted (retention drops whole chunks)."""
    result = await db.execute(
        text(
            "INSERT INTO alert_event (time, alert_id, node_id, kind, severity, message, payload, "
            "author) VALUES (COALESCE(:t, now()), :a, :n, :k, :s, :m, CAST(:p AS jsonb), :u)"
            " RETURNING id"
        ),
        {
            "t": at,
            "a": alert_id,
            "n": node_id,
            "k": kind,
            "s": severity,
            "m": message[:1000],  # a closing reason names every rule that changed
            "p": json.dumps(payload or {}, default=str),
            "u": author,
        },
    )
    return int(result.scalar_one())


async def open_alert(
    db: AsyncSession,
    *,
    dedup_key: str,
    source: str,
    severity: str,
    title: str,
    node_id: int | None,
    item_id: int | None = None,
    rule_key: str | None = None,
    detail: dict[str, Any] | None = None,
    value: float | None = None,
    at: datetime | None = None,
) -> Alert | None:
    """Open an alert unless one with this key is already open (returns None then, no error)."""
    stmt = (
        insert(Alert)
        .values(
            dedup_key=dedup_key,
            source=source,
            rule_key=rule_key,
            node_id=node_id,
            item_id=item_id,
            severity=severity,
            state="active",
            title=title[:200],
            detail=detail or {},
            value=value,
            **({"opened_at": at, "last_seen_at": at} if at is not None else {}),
        )
        .on_conflict_do_nothing(
            index_elements=["dedup_key"], index_where=text("state <> 'resolved'")
        )
        .returning(Alert.id)
    )
    new_id = (await db.execute(stmt)).scalar_one_or_none()
    if new_id is None:
        return None
    alert = await db.get(Alert, new_id)
    if alert is None:  # pragma: no cover - just inserted
        return None
    await log_event(
        db,
        "opened",
        title,
        alert_id=alert.id,
        node_id=node_id,
        severity=severity,
        payload={"value": value, "rule": rule_key, **(detail or {})},
        at=at,
    )
    return alert


async def get_open(db: AsyncSession, dedup_key: str) -> Alert | None:
    return (
        await db.execute(
            select(Alert).where(Alert.dedup_key == dedup_key, Alert.state.in_(OPEN_STATES))
        )
    ).scalar_one_or_none()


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


async def _current(db: AsyncSession, alert: Alert) -> None:
    """Lock the alarm and read it again: the instance may be older than what an operator did."""
    await db.flush()  # what this pass already changed is written first, then read back
    await db.refresh(alert, with_for_update=True)


async def change_severity(
    db: AsyncSession,
    alert: Alert,
    severity: str,
    *,
    rule_key: str | None,
    value: float | None,
    reason: str | None = None,
) -> None:
    """Escalation re-opens an acknowledged alert (it needs attention again); de-escalation keeps
    the state."""
    await _current(db, alert)
    if alert.state == "resolved":
        return  # an operator (or another pass) closed it after this one read it: nothing to change
    up = RANK[severity] > RANK[alert.severity]
    old = alert.severity
    alert.severity = severity
    alert.rule_key = rule_key
    alert.value = value
    alert.last_seen_at = datetime.now(UTC)
    if up and alert.state == "acknowledged":
        alert.state = "active"
    await log_event(
        db,
        "escalated" if up else "de-escalated",
        f"{alert.title}: {old} -> {severity}" + (f" ({reason})" if reason else ""),
        alert_id=alert.id,
        node_id=alert.node_id,
        severity=severity,
        payload={"from": old, "to": severity, "value": value, "rule": rule_key, "reason": reason},
    )


async def resolve(
    db: AsyncSession,
    alert: Alert,
    *,
    by: str,
    reason: str,
    value: float | None = None,
    at: datetime | None = None,
) -> None:
    await _current(db, alert)
    if alert.state == "resolved":
        raise AlertError("La alerta ya está resuelta.")
    alert.state = "resolved"
    alert.resolved_at = at or datetime.now(UTC)
    alert.resolved_by = by[:64]
    await log_event(
        db,
        "resolved",
        f"{alert.title}: resuelta ({reason})",
        alert_id=alert.id,
        node_id=alert.node_id,
        severity=alert.severity,
        payload={"by": by, "reason": reason, "value": value},
        author=None if by == "auto" else by,
        at=at,
    )


async def acknowledge(db: AsyncSession, alert: Alert, user: str, note: str = "") -> None:
    if alert.state == "resolved":
        raise AlertError("No se puede reconocer una alerta ya resuelta.")
    if alert.state == "acknowledged":
        raise AlertError("La alerta ya está reconocida.")
    alert.state = "acknowledged"
    alert.acked_at = datetime.now(UTC)
    alert.acked_by = user[:64]
    db.add(AlertLabel(alert_id=alert.id, kind="ack", value=note[:500], author=user[:64]))
    await log_event(
        db,
        "acked",
        f"{alert.title}: reconocida por {user}",
        alert_id=alert.id,
        node_id=alert.node_id,
        severity=alert.severity,
        payload={"note": note[:200]},
        author=user,
    )


LABEL_KINDS = {"root_cause": "Causa raíz", "note": "Nota", "false_positive": "Falso positivo"}


async def add_label(db: AsyncSession, alert: Alert, kind: str, value: str, user: str) -> None:
    if kind not in LABEL_KINDS:
        raise AlertError("Tipo de etiqueta inválido.")
    value = value.strip()
    if not value and kind != "false_positive":
        raise AlertError("El texto no puede estar vacío.")
    if kind == "root_cause":
        alert.root_cause = value[:300]
    db.add(AlertLabel(alert_id=alert.id, kind=kind, value=value[:500], author=user[:64]))
    await log_event(
        db,
        "label",
        f"{LABEL_KINDS[kind]}: {value[:120]}",
        alert_id=alert.id,
        node_id=alert.node_id,
        severity="info",
        payload={"kind": kind},
        author=user,
    )
