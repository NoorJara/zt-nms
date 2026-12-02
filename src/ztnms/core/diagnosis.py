"""Persistence of node diagnoses (ADR-095): queue, claim, save and read. No network here.

The queue is the table itself. An alarm that opens enqueues ONE row for its episode (``alert_id``
is unique), in the same transaction that opened it; the worker claims rows with ``SKIP LOCKED`` and
runs them whether or not the web or the chat are open. A claimed row that stays «running» (a worker
that died) is released after ``STALE_S``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import Alert, Node, NodeDiagnosis

STALE_S = 600
# what the status check wrote in ``node.mon_detail``: the detector is the SNMP query (there is no
# ICMP detector yet; the diagnosis itself tries ICMP and records it as its own attempt)
_ICMP_WORDS = ("icmp", "ping")


def trigger_of(node: Node) -> tuple[str, str]:
    """(origin, detail) of an alarm of a silent node, from what the detector recorded."""
    detail = (node.mon_detail or "").strip()
    low = detail.lower()
    if any(w in low for w in _ICMP_WORDS):
        return "icmp", detail[:200] or "ICMP sin respuesta"
    return "snmp", detail[:200] or "consulta SNMP sin respuesta"


async def enqueue_for_alert(db: AsyncSession, alert: Alert, node: Node) -> int | None:
    """The automatic diagnosis of this alarm episode; None if it already has one."""
    kind, detail = trigger_of(node)
    stmt = (
        insert(NodeDiagnosis)
        .values(
            node_id=node.id,
            alert_id=alert.id,
            origin="alarm",
            goal="full",
            trigger=kind,
            trigger_detail=detail,
            status="pending",
        )
        .on_conflict_do_nothing(
            index_elements=["alert_id"], index_where=NodeDiagnosis.alert_id.is_not(None)
        )
        .returning(NodeDiagnosis.id)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def claim_next(db: AsyncSession, now: datetime | None = None) -> NodeDiagnosis | None:
    """The oldest pending diagnosis (or one stuck «running»), marked running. Caller commits."""
    now = now or datetime.now(UTC)
    stale = now - timedelta(seconds=STALE_S)
    row = (
        await db.execute(
            select(NodeDiagnosis)
            .where(
                (NodeDiagnosis.status == "pending")
                | ((NodeDiagnosis.status == "running") & (NodeDiagnosis.started_at < stale))
            )
            .order_by(NodeDiagnosis.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    row.status, row.started_at = "running", now
    await db.flush()
    return row


async def create_adhoc(db: AsyncSession, node_id: int, *, origin: str, goal: str) -> NodeDiagnosis:
    """A diagnosis asked for from the chat or the API: no alarm, run inline."""
    row = NodeDiagnosis(
        node_id=node_id,
        origin=origin,
        goal=goal,
        status="running",
        started_at=datetime.now(UTC),
    )
    db.add(row)
    await db.flush()
    return row


async def finish(
    db: AsyncSession,
    row: NodeDiagnosis,
    *,
    attempts: list[dict[str, Any]],
    checks: dict[str, Any],
    reached_by: str | None,
    node_state: str,
    conclusion: str,
    failed: bool = False,
) -> None:
    row.attempts, row.checks, row.reached_by = attempts, checks, reached_by
    row.node_state, row.conclusion = node_state, conclusion
    row.status, row.finished_at = ("failed" if failed else "done"), datetime.now(UTC)
    await db.flush()


async def for_alert(db: AsyncSession, alert_id: int) -> NodeDiagnosis | None:
    return (
        await db.execute(select(NodeDiagnosis).where(NodeDiagnosis.alert_id == alert_id))
    ).scalar_one_or_none()


async def latest_for_node(db: AsyncSession, node_id: int) -> NodeDiagnosis | None:
    return (
        await db.execute(
            select(NodeDiagnosis)
            .where(NodeDiagnosis.node_id == node_id, NodeDiagnosis.status.in_(("done", "failed")))
            .order_by(NodeDiagnosis.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def release_stuck(db: AsyncSession, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    res = await db.execute(
        update(NodeDiagnosis)
        .where(
            NodeDiagnosis.status == "running",
            NodeDiagnosis.started_at < now - timedelta(seconds=STALE_S),
        )
        .values(status="pending")
    )
    return int(getattr(res, "rowcount", 0) or 0)
