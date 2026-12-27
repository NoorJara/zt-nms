"""Node reachability check (ADR-033 D1): one SNMP GET of ``sysUpTime`` per node every
``ZTNMS_STATUS_CHECK_S`` seconds. It is NOT the poller (M8): it keeps no series, only the node's
current ``mon_status``:

* ``up``          answers, no recent reboot and no failed pipeline stage;
* ``warning``     answers but rebooted within the last hour, or a pipeline stage failed;
* repeated silence or an explicit SNMP access error is a warning; this check cannot prove
  physical or independent network unreachability;
* ``unmonitored`` no SNMP credential applies.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import coverage, monpolicy, weekly
from ztnms.core import inventory as inv
from ztnms.core import policy as pol
from ztnms.core.config import Settings
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.events import emit, node_ref, purge
from ztnms.core.inventory import SnmpProfile
from ztnms.core.logging import get_logger
from ztnms.core.models import Node, NodeStage, Policy
from ztnms.core.modules import WorkerContext
from ztnms.modules.snmp.client import ErrorKind, SnmpClient, SnmpError

log = get_logger("ztnms.status")
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
RECENT_REBOOT_TICKS = 3600 * 100  # TimeTicks are 1/100 s
WARN_AFTER_FAILURES = 2
ACCESS_FAILURES = {
    ErrorKind.UNKNOWN_USER,
    ErrorKind.AUTH_FAILURE,
    ErrorKind.DECRYPTION,
    ErrorKind.SECURITY_LEVEL,
    ErrorKind.NO_ACCESS,
}
PARALLEL = 20
LABELS = {"up": "UP", "down": "DOWN", "warning": "WARNING", "unmonitored": "sin monitorear"}


@dataclass(frozen=True, slots=True)
class Next:
    status: str
    fail_count: int
    reason: str | None = None


def next_status(
    *,
    previous: str,
    fail_count: int,
    answered: bool,
    ticks: int | None,
    previous_ticks: int | None,
    stage_failed: bool,
    failure_kind: ErrorKind | None = None,
) -> Next:
    """The state machine, pure (unit tested)."""
    if not answered:
        if failure_kind in ACCESS_FAILURES:
            return Next("warning", 0, "acceso SNMP rechazado")
        if failure_kind not in (None, ErrorKind.TIMEOUT):
            return Next("warning", 0, "consulta SNMP fallida")
        fails = fail_count + 1
        if fails >= WARN_AFTER_FAILURES:
            return Next("warning", fails, "SNMP sin respuesta en consultas consecutivas")
        return Next(
            previous if previous != "down" else "warning",
            fails,
            "SNMP sin respuesta en la última consulta",
        )
    rebooted = ticks is not None and previous_ticks is not None and ticks < previous_ticks
    if rebooted or (ticks is not None and ticks < RECENT_REBOOT_TICKS):
        return Next("warning", 0, "reinicio reciente")
    if stage_failed:
        return Next("warning", 0, "una etapa de incorporación falló")
    return Next("up", 0)


def _destination(node: Node) -> tuple[object, ...]:
    """What a probe depends on: where it is sent and which credential/profile applies."""
    return (str(node.mgmt_ip), node.snmp_credential_id, node.site_id, node.role)


async def _get_ticks(node: Node, profile: SnmpProfile, wait_s: float) -> int | None:
    async with SnmpClient(str(node.mgmt_ip), profile, timeout=wait_s, retries=0) as client:
        got = await client.get([SYS_UPTIME])
    value = next(iter(got.values()), None)
    return (
        int(value)
        if isinstance(value, int) or (isinstance(value, str) and value.isdigit())
        else None
    )


async def poller_covered_nodes(
    db: AsyncSession, expected: int = 0, *, now: datetime | None = None
) -> set[int]:
    """Nodes whose state the poller maintains (M6): they have active SNMP items AND the poller
    shard that owns them is alive (it recorded a cycle in the last 5 minutes). A shard that fell
    does not hide behind a healthy one, and a node with only CLI items is not covered by the SNMP
    poller: this check keeps covering those and the nodes of a dead shard (audit #5)."""
    # cycles only: a node read rarely keeps being checked by the fallback
    layout = await coverage.shards(db, expected, reports=False)
    if layout is None or not layout.alive:
        return set()
    rows = await db.execute(
        text(
            "SELECT c.node_id, n.site_id, n.role, n.vendor, n.attrs->>'import_batch', "
            "bool_or(c.category IN ('base', 'alarms')) AS continuous FROM monitored_item m "
            "JOIN catalog_item c ON c.id = m.catalog_item_id "
            "JOIN node n ON n.id = c.node_id "
            "WHERE m.enabled AND c.gone_at IS NULL AND m.origin <> 'internal' "
            "AND COALESCE(c.attrs->>'source', 'snmp') <> 'cli' "
            "AND (c.node_id % :total) = ANY(:alive) "
            "GROUP BY c.node_id, n.site_id, n.role, n.vendor, n.attrs"
        ),
        {"total": layout.total, "alive": sorted(layout.alive)},
    )
    policies = await db.scalars(select(Policy).where(Policy.settings.op("?")("poll_window")))
    layers = {pol.scope_key(p): p.settings for p in policies}
    named = await monpolicy.collection_layers(db)
    records = rows.all()
    for node, site, role, vendor, batch, _continuous in records:
        layers[("named", node)] = monpolicy.linked_windows(named, node, site, role, vendor, batch)
    now = now or datetime.now(UTC)
    return {
        node
        for node, site, role, _vendor, _batch, continuous in records
        if continuous
        or weekly.permits(pol.inherited_value(layers, node, site, role, "poll_window")[1], now)
    }


async def check_all(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> dict[str, int]:
    """One round over every node. Returns counts per resulting status."""
    box = SecretBox(settings.secret_key)
    jobs: list[tuple[int, SnmpProfile, tuple[object, ...]]] = []
    async with factory() as db:
        nodes = list((await db.execute(select(Node).where(Node.origin != "internal"))).scalars())
        covered = await poller_covered_nodes(db, settings.poller_shards_total)
        nodes = [n for n in nodes if n.id not in covered]
        failed = {
            r for (r,) in (
                await db.execute(select(NodeStage.node_id).where(NodeStage.status == "failed"))
            ).all()
        }  # fmt: skip
        for node in nodes:
            try:
                eff = await inv.effective_profile(
                    db,
                    box,
                    node_cred_id=node.snmp_credential_id,
                    site_id=node.site_id,
                    role=node.role,
                )
            except CryptoError:
                eff = None
            if eff is None:
                await apply_status(
                    db, node, answered=False, ticks=None, unmonitored=True, stage_failed=False
                )
            else:
                jobs.append((node.id, eff.profile, _destination(node)))
        await db.commit()
    sem = asyncio.Semaphore(PARALLEL)

    stale: set[int] = set()

    async def one(
        node_id: int, profile: SnmpProfile, planned: tuple[object, ...]
    ) -> tuple[int, int | None, bool, ErrorKind | None]:
        async with factory() as db:
            node = await db.get(Node, node_id)
        if node is None:
            return node_id, None, False, None
        if _destination(node) != planned:
            # the address or the credential changed after the profile was chosen: never mix them
            stale.add(node_id)
            return node_id, None, False, None
        async with sem:
            try:
                return node_id, await _get_ticks(node, profile, 2.0), True, None
            except SnmpError as exc:
                return node_id, None, False, exc.kind
            except (TimeoutError, OSError):
                return node_id, None, False, ErrorKind.TIMEOUT

    results = await asyncio.gather(*(one(i, p, d) for i, p, d in jobs))
    planned_by_id = {i: d for i, _p, d in jobs}
    async with factory() as db:
        for node_id, ticks, answered, failure_kind in results:
            found = await db.get(Node, node_id)
            if found is not None and (
                node_id in stale or _destination(found) != planned_by_id[node_id]
            ):
                continue  # configuration changed during the round: the next round checks it again
            if found is not None:
                await apply_status(
                    db, found, answered=answered, ticks=ticks, unmonitored=False,
                    stage_failed=node_id in failed, failure_kind=failure_kind,
                )  # fmt: skip
        await purge(db, settings.event_retention_days)
        await db.commit()
        counts: dict[str, int] = {}
        for node in (await db.execute(select(Node).where(Node.origin != "internal"))).scalars():
            counts[node.mon_status] = counts.get(node.mon_status, 0) + 1
    return counts


async def apply_status(
    db: AsyncSession,
    node: Node,
    *,
    answered: bool,
    ticks: int | None,
    unmonitored: bool,
    stage_failed: bool,
    failure_kind: ErrorKind | None = None,
) -> None:
    now = datetime.now(UTC)
    previous = node.mon_status
    if unmonitored:
        new = Next("unmonitored", 0, "sin credencial SNMP")
    else:
        new = next_status(
            previous=previous,
            fail_count=node.mon_fail_count,
            answered=answered,
            ticks=ticks,
            previous_ticks=node.mon_uptime_ticks,
            stage_failed=stage_failed,
            failure_kind=failure_kind,
        )
    node.mon_fail_count = new.fail_count
    node.mon_status_at = now
    node.mon_detail = new.reason
    if answered:
        node.mon_last_ok_at = now
        node.mon_uptime_ticks = ticks
    if new.status != previous:
        node.mon_status = new.status
        severity = {"down": "error", "warning": "warn"}.get(new.status, "info")
        name = node.label
        text = f"{name}: {LABELS.get(previous, previous)} → {LABELS[new.status]}"
        await emit(
            db,
            "status",
            text + (f" ({new.reason})" if new.reason else ""),
            node_id=node.id,
            severity=severity,
            data={
                "node": await node_ref(db, node),
                "from": previous,
                "to": new.status,
                "reason": new.reason or "",
            },
        )


async def status_check(ctx: WorkerContext) -> None:
    if ctx.db is None:
        raise RuntimeError("the status_check worker needs the database")
    interval = int(ctx.settings.status_check_s)
    while True:
        try:
            counts = await check_all(ctx.db, ctx.settings)
            log.info("status_check_done", **counts)
        except Exception as exc:  # keep the worker alive
            log.warning("status_check_failed", error=type(exc).__name__)
        await asyncio.sleep(interval)
