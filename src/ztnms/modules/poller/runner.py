"""Poller engine (M6, ADR-035): plan what is due, read it per node over SNMP, store the samples.

Nothing here knows a vendor or a metric: it reads the OIDs the catalog recorded at discovery
(``catalog_item.oid``) for the items the operator activated (``monitored_item``). The database is
used only in ``plan`` and ``store`` (a session is never shared between concurrent reads)."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from hashlib import blake2s
from typing import Any

from sqlalchemy import bindparam, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import inventory as inv
from ztnms.core import monpolicy, series, weekly
from ztnms.core import policy as pol
from ztnms.core.bus import notify
from ztnms.core.config import Settings
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.events import emit
from ztnms.core.logging import get_logger
from ztnms.core.models import CatalogItem, MonitoredItem, Node, NodeStage, Policy
from ztnms.core.series_enums import state_name
from ztnms.modules.discovery.status import apply_status
from ztnms.modules.poller.backoff import Availability, Backoff, classify, gap_cycles, push_slot
from ztnms.modules.poller.interpret import Prev, counter_rate, scaled
from ztnms.modules.poller.snmp_cache import SnmpCache
from ztnms.modules.snmp.client import ErrorKind, SnmpClient, SnmpError, SnmpTiming

SYS_UPTIME = "1.3.6.1.2.1.1.3.0"  # read with every job: reboot detection and node state
PDU_SIZE = 20
Value = int | str | None


log = get_logger("ztnms.poller")


@dataclass(frozen=True, slots=True)
class PollItem:
    monitored_id: int
    item_id: int  # catalog_item.id: the series key
    oid: str
    vtype: str  # gauge | counter32 | counter64 | enum | text
    metric: str
    attrs: dict[str, Any]
    lag_s: float = 0.0
    source: str = "snmp"  # snmp | cli (an item read from a command output, piece C2)
    window: str | None = None
    due_at: datetime | None = None
    interval_s: int = 0
    offset_s: int = 0


@dataclass(slots=True)
class JobTrace:
    started_at: datetime | None = None
    snmp: SnmpTiming | None = None
    failure: str | None = None
    completed: bool = False


@dataclass(slots=True)
class NodeJob:
    node_id: int
    host: str
    profile: Any  # inv.SnmpProfile | None
    items: list[PollItem]
    timeout_s: float
    retries: int
    lag_s: float = 0.0
    kind: str = "snmp"  # snmp | cli: the CLI lane has its own jobs, limits and reader
    trace: JobTrace = field(default_factory=JobTrace)
    # address and credential the job was built with: stored only if the node still has them
    destination: tuple[object, ...] | None = None


def destination_of(node: Node) -> tuple[object, ...]:
    """What a reading depends on: where it was sent and which credential applies to the node."""
    return (str(node.mgmt_ip), node.snmp_credential_id, node.site_id, node.role)


@dataclass(slots=True)
class Reading:
    """What the device answered for one job (no interpretation yet)."""

    ok: bool
    error: str | None = None
    values: dict[str, Value] = field(default_factory=dict)
    item_errors: dict[str, str] = field(default_factory=dict)  # key -> why this item has no value
    failure_kind: ErrorKind | None = None
    configured: bool = True


@dataclass(slots=True)
class JobResult:
    node_id: int
    answered: bool
    error: str | None
    uptime_ticks: int | None
    numeric: list[tuple[int, float]] = field(default_factory=list)  # (item_id, value)
    states: list[tuple[int, int, str, str]] = field(default_factory=list)  # item, mon, metric, text
    last: list[tuple[int, float | None, str | None, str | None]] = field(default_factory=list)
    errors: int = 0
    duration_ms: int = 0
    lag_s: float = 0.0
    kind: str = "snmp"
    destination: tuple[object, ...] | None = None
    queue_ms: float = 0.0
    read_ms: float = 0.0
    process_ms: float = 0.0
    persist_ms: float = 0.0
    wall_ms: float = 0.0
    pool_ms: float = 0.0
    sql_ms: float = 0.0
    commit_ms: float = 0.0
    sql_started_at: datetime | None = None
    sql_committed_at: datetime | None = None
    next_due_at: datetime | None = None
    coalesced: int = 0
    schedule: list[PollItem] = field(default_factory=list)
    failure_kind: ErrorKind | None = None
    configured: bool = True
    started_at: datetime | None = None
    availability: str | None = None  # backoff.Availability of the target after this read
    backoff_gap: int = 1  # cycles until the next attempt (1: the normal cadence)


Reader = Callable[[NodeJob], Awaitable[Reading]]


def norm_oid(oid: str) -> str:
    return oid.strip().lstrip(".")


# What an SNMP failure on ONE request tells about the node: the device ANSWERED (an error-status or
# a malformed reply: only the items of that request are lost) or it did NOT (timeout, access or
# security refusal: nothing more can be read this round).
_ANSWERED_WITH_ERROR = {ErrorKind.ERROR_STATUS, ErrorKind.PROTOCOL}


async def snmp_reader(job: NodeJob, *, cache: SnmpCache | None = None) -> Reading:
    """Read the job's OIDs in requests of ``PDU_SIZE``. A failed request never discards what the
    earlier ones returned: the node's reachability (some request was answered) is kept apart from
    the error of each affected item (``item_errors``)."""
    if job.profile is None:
        if cache is not None:
            cache.invalidate(job.host)
        return Reading(False, "sin credencial SNMP", configured=False)
    oids = [SYS_UPTIME, *sorted({norm_oid(i.oid) for i in job.items})]
    chunks = [oids[i : i + PDU_SIZE] for i in range(0, len(oids), PDU_SIZE)]
    values: dict[str, Value] = {}
    item_errors: dict[str, str] = {}
    answered = False
    first_error = "tiempo de espera agotado"
    failure_kind = ErrorKind.TIMEOUT
    connection = (
        cache.lease(job.host, job.profile, job.timeout_s, job.retries, job.trace.snmp)
        if cache is not None
        else SnmpClient(
            job.host, job.profile, timeout=job.timeout_s, retries=job.retries, timing=job.trace.snmp
        )
    )
    try:
        async with connection as client:
            for n, chunk in enumerate(chunks):
                try:
                    got = await client.get(chunk)
                except SnmpError as exc:
                    if not answered and not item_errors:
                        first_error = exc.message
                        failure_kind = exc.kind
                    if exc.kind in _ANSWERED_WITH_ERROR:
                        answered = True  # the device replied: only this request's items are lost
                        for oid in chunk:
                            item_errors[oid] = exc.message[:200]
                        continue
                    _interrupted(item_errors, chunks[n:], exc.message)
                    break
                except (TimeoutError, OSError):
                    _interrupted(item_errors, chunks[n:], "tiempo de espera agotado")
                    break
                answered = True
                values.update({norm_oid(k): v for k, v in got.items()})
            if cache is not None and client.timing is not None:
                job.trace.snmp = replace(client.timing)
    except SnmpError as exc:  # opening the client failed: nothing was read
        return Reading(False, exc.message, failure_kind=exc.kind)
    except (TimeoutError, OSError):
        return Reading(False, "tiempo de espera agotado")
    if not answered:
        return Reading(False, first_error, failure_kind=failure_kind)
    return Reading(True, None, values, item_errors)


def _interrupted(item_errors: dict[str, str], pending: list[list[str]], why: str) -> None:
    """The reading stopped: the items of the failed request and of those not tried carry the why."""
    for chunk in pending:
        for oid in chunk:
            item_errors[oid] = f"lectura interrumpida: {why}"[:200]


# --- plan ---------------------------------------------------------------------------------------

CLI_MIN_INTERVAL_S = 300  # a CLI item is never read more often than this, whatever its interval

DUE_SQL = text(
    f"""
    SELECT m.id AS monitored_id, c.id AS item_id, c.node_id, c.oid, c.value_type, c.metric_key,
           c.category, c.attrs, n.site_id, n.role, n.vendor, n.attrs->>'import_batch' AS batch,
           COALESCE(c.attrs->>'source', 'snmp') AS source,
           timing.interval_s, due.at AS due_at, m.created_at, host(n.mgmt_ip) AS host,
           COALESCE(EXTRACT(EPOCH FROM (CAST(:now AS timestamptz) - due.at)), 0) AS lag_s
    FROM monitored_item m
    JOIN catalog_item c ON c.id = m.catalog_item_id
    JOIN node n ON n.id = c.node_id
    CROSS JOIN LATERAL (
        SELECT GREATEST(m.interval_s, CASE WHEN c.attrs->>'source' = 'cli'
                                          THEN {CLI_MIN_INTERVAL_S} ELSE 0 END) AS interval_s
    ) timing
    CROSS JOIN LATERAL (
        SELECT COALESCE(m.poll_slot_at, m.last_polled_at)
             + make_interval(secs => timing.interval_s) AS at
    ) due
    WHERE m.enabled AND c.gone_at IS NULL
      AND m.origin <> 'internal'  -- the system's own metrics are fed by code, never by SNMP
      AND (n.id % :total) = :idx
      AND m.id <> ALL(CAST(:skip AS int[]))  -- items whose job is still in flight (audit #6)
      AND (due.at IS NULL OR due.at <= CAST(:now AS timestamptz))
    ORDER BY c.node_id, c.id
    """  # noqa: S608 - a module constant, not input
).bindparams(bindparam("now", value=None))


def phase_offset(host: str, lane: str, interval_s: int) -> int:
    """Stable per address and lane. Leave two seconds for ordinary tick granularity."""
    bucket = int.from_bytes(blake2s(f"{host}/{lane}".encode(), digest_size=4).digest(), "big")
    return bucket % max(1, interval_s - 2)


async def next_snmp_release(
    db: AsyncSession,
    node: Node,
    settings: Settings,
    policy: pol.EffectivePolicy,
    *,
    now: datetime,
) -> datetime | None:
    """Earliest configured SNMP release, before checking live shard and cupo availability."""
    rows = await db.execute(
        select(
            MonitoredItem.interval_s,
            MonitoredItem.poll_slot_at,
            MonitoredItem.last_polled_at,
            MonitoredItem.created_at,
            CatalogItem.category,
        )
        .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
        .where(
            CatalogItem.node_id == node.id,
            CatalogItem.gone_at.is_(None),
            MonitoredItem.enabled.is_(True),
            MonitoredItem.origin != "internal",
            CatalogItem.attrs["source"].astext.is_distinct_from("cli"),
        )
        .distinct()
    )
    earliest = None
    host = str(node.mgmt_ip)
    for interval, slot, last, created, category in rows:
        previous = slot or last
        nominal = previous + timedelta(seconds=interval) if previous is not None else created
        release = max(now, nominal)
        if settings.poller_spread_starts:
            current, _ = advance_slot(nominal, release, interval)
            release = max(
                release, current + timedelta(seconds=phase_offset(host, "snmp", interval))
            )
        window = (
            weekly.parse(policy.get("poll_window")) if category not in weekly.CRITICAL else None
        )
        if window is not None:
            release = window.next_open(release)
        if earliest is None or release < earliest:
            earliest = release
    return earliest


async def shard_destinations(db: AsyncSession, settings: Settings) -> int:
    """SNMP destinations of this shard: the nodes with an enabled item, split as DUE_SQL does."""
    shard = settings.shard
    row = await db.execute(
        text(
            "SELECT count(DISTINCT n.id) FROM monitored_item m "
            "JOIN catalog_item c ON c.id = m.catalog_item_id JOIN node n ON n.id = c.node_id "
            "WHERE m.enabled AND c.gone_at IS NULL AND (n.id % :total) = :idx"
        ),
        {"total": shard.total, "idx": shard.index},
    )
    return int(row.scalar_one())


async def plan(
    db: AsyncSession,
    settings: Settings,
    *,
    skip_nodes: set[int] | None = None,
    skip_cli_nodes: set[int] | None = None,
    skip_items: set[int] | None = None,
    limits: dict[str, int] | None = None,
    now: datetime | None = None,
) -> list[NodeJob]:
    """Jobs with everything that is due now (this shard's nodes only): one SNMP job per node and,
    apart, one CLI job per node for its command items (a slow SSH session never holds up SNMP).
    ``skip_items`` are the monitored items whose job is still in flight: they are not planned
    again, so a node with several SNMP slots only gets a second job for OTHER due items."""
    now = now or datetime.now(UTC)
    shard = settings.shard
    rows = (
        (
            await db.execute(
                DUE_SQL,
                {
                    "total": shard.total,
                    "idx": shard.index,
                    "skip": sorted(skip_items or ()),
                    "now": now,
                },
            )
        )
        .mappings()
        .all()
    )
    by_node: dict[tuple[int, str], list[PollItem]] = {}
    layers = {}
    if rows:
        policies = await db.scalars(select(Policy).where(Policy.settings.op("?")("poll_window")))
        layers = {pol.scope_key(p): p.settings for p in policies}
    named = await monpolicy.collection_layers(db) if rows else {}
    priority: set[tuple[int, str]] = set()
    for r in rows:
        kind = "cli" if r["source"] == "cli" else "snmp"
        if r["node_id"] in ((skip_cli_nodes if kind == "cli" else skip_nodes) or ()):
            continue
        window = None
        if r["category"] not in weekly.CRITICAL:
            if named and ("named", r["node_id"]) not in layers:
                layers[("named", r["node_id"])] = monpolicy.linked_windows(
                    named, r["node_id"], r["site_id"], r["role"], r["vendor"], r["batch"]
                )
            _, window = pol.inherited_value(
                layers, r["node_id"], r["site_id"], r["role"], "poll_window"
            )
            if not weekly.permits(window, now):
                continue
        due_at = r["due_at"]
        lag_s = max(0.0, float(r["lag_s"]))
        offset = 0
        if settings.poller_spread_starts:
            due_at = due_at or r["created_at"]
            offset = phase_offset(r["host"], kind, r["interval_s"])
            current, _ = advance_slot(due_at, now, r["interval_s"])
            eligible_at = current + timedelta(seconds=offset)
            if now < eligible_at:
                continue
            lag_s = (now - eligible_at).total_seconds()
        if r["category"] in weekly.CRITICAL:
            priority.add((r["node_id"], kind))
        by_node.setdefault((r["node_id"], kind), []).append(
            PollItem(
                r["monitored_id"],
                r["item_id"],
                f"cli:{r['item_id']}" if kind == "cli" else r["oid"],  # the key of its value
                r["value_type"],
                r["metric_key"],
                dict(r["attrs"] or {}),
                lag_s,
                kind,
                window,
                due_at,
                r["interval_s"],
                offset,
            )
        )
    if not by_node:
        return []
    box = SecretBox(settings.secret_key)
    jobs: list[NodeJob] = []
    order = sorted(
        by_node, key=lambda key: (-max(i.lag_s for i in by_node[key]), key not in priority, key)
    )
    room = limits.copy() if limits is not None else None
    for node_id, kind in order:
        if room is not None:
            if room[kind] == 0:
                continue
            room[kind] -= 1
        items = by_node[(node_id, kind)]
        node = await db.get(Node, node_id)
        if node is None:
            continue
        if kind == "cli":  # the CLI reader resolves its own access; no SNMP profile here
            jobs.append(
                NodeJob(
                    node_id,
                    str(node.mgmt_ip),
                    None,
                    items,
                    settings.poller_timeout_s,
                    0,
                    lag_s=max(i.lag_s for i in items),
                    kind="cli",
                    destination=destination_of(node),
                )
            )
            continue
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
        jobs.append(
            NodeJob(
                node_id,
                str(node.mgmt_ip),
                eff.profile if eff else None,
                items,
                settings.poller_timeout_s,
                settings.poller_retries,
                lag_s=max(i.lag_s for i in items),
                destination=destination_of(node),
            )
        )
    return jobs


# --- interpret ----------------------------------------------------------------------------------


class Baselines:
    """Previous raw counter values, per item, in memory (the first sample after a restart only sets
    the baseline)."""

    def __init__(self) -> None:
        self._prev: dict[int, Prev] = {}

    def rate(
        self, item_id: int, raw: int, at: float, uptime: int | None, bits: int
    ) -> float | None:
        rate, new = counter_rate(self._prev.get(item_id), raw, at, uptime, bits)
        self._prev[item_id] = new
        return rate


def _int(value: Value) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def interpret(job: NodeJob, reading: Reading, baselines: Baselines, now_epoch: float) -> JobResult:
    res = JobResult(
        job.node_id,
        reading.ok,
        reading.error,
        None,
        lag_s=job.lag_s,
        kind=job.kind,
        failure_kind=reading.failure_kind,
        configured=reading.configured,
        destination=job.destination,
    )
    if not reading.ok:
        res.errors = len(job.items)
        res.last = [
            (i.monitored_id, None, None, (reading.error or "sin respuesta")[:200])
            for i in job.items
        ]
        return res
    res.uptime_ticks = _int(reading.values.get(SYS_UPTIME))
    for it in job.items:
        raw = reading.values.get(norm_oid(it.oid))
        if raw is None:
            res.errors += 1
            why = reading.item_errors.get(norm_oid(it.oid)) or "el equipo no devolvió valor"
            res.last.append((it.monitored_id, None, None, why[:200]))
            continue
        if it.vtype in ("counter32", "counter64"):
            n = _int(raw)
            if n is None:
                res.errors += 1
                res.last.append((it.monitored_id, None, None, "valor no numérico"))
                continue
            rate = baselines.rate(
                it.item_id, n, now_epoch, res.uptime_ticks, 32 if it.vtype == "counter32" else 64
            )
            if rate is None:
                res.last.append((it.monitored_id, None, None, None))  # baseline only
            else:
                res.numeric.append((it.item_id, rate))
                res.last.append((it.monitored_id, rate, None, None))
        elif it.vtype == "enum":
            code = _int(raw)
            if code is None:
                res.errors += 1
                res.last.append((it.monitored_id, None, None, "valor no numérico"))
                continue
            name = state_name(it.metric, code)
            res.states.append((it.item_id, it.monitored_id, it.metric, name))
            res.last.append((it.monitored_id, float(code), name, None))
        elif it.vtype == "text":
            txt = str(raw)[:200]
            res.states.append((it.item_id, it.monitored_id, it.metric, txt))
            res.last.append((it.monitored_id, None, txt[:64], None))
        else:  # gauge
            value = scaled(it.attrs, raw)
            if value is None:
                res.errors += 1
                res.last.append(
                    (it.monitored_id, None, None, "sin dato (valor inválido del equipo)")
                )
                continue
            res.numeric.append((it.item_id, value))
            res.last.append((it.monitored_id, value, None, None))
    return res


# --- store --------------------------------------------------------------------------------------


def advance_slot(first_due: datetime, through: datetime, interval_s: int) -> tuple[datetime, int]:
    """Skip earlier deadlines once and retain the deadline phase across overruns and restarts."""
    interval = timedelta(seconds=interval_s)
    skipped = max(0, (through - first_due) // interval)
    return first_due + skipped * interval, skipped


ALIVE_WINDOW_S = 900  # a sign of life older than this says nothing about now


async def alive_elsewhere(db: AsyncSession, node_id: int, now: datetime) -> bool:
    """A fresh sign of life through another protocol: a neighbour saw this node over LLDP (CLI
    discovery), a trap arrived from it or a CLI item of the node was read without error.
    Looked up only for a target already silent for SNMP."""
    since = now - timedelta(seconds=ALIVE_WINDOW_S)
    lldp = await db.execute(
        text(
            "SELECT 1 FROM lldp_neighbor WHERE remote_node_id = :n AND state = 'active' "
            "AND last_seen_at >= :since LIMIT 1"
        ),
        {"n": node_id, "since": since},
    )
    if lldp.first() is not None:
        return True
    trap = await db.execute(
        text(
            "SELECT 1 FROM alert_event WHERE node_id = :n AND kind = 'trap' "
            "AND time >= :since LIMIT 1"
        ),
        {"n": node_id, "since": since},
    )
    if trap.first() is not None:
        return True
    cli = await db.execute(
        text(
            "SELECT 1 FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id "
            "WHERE c.node_id = :n AND c.attrs->>'source' = 'cli' AND m.enabled "
            "AND m.last_error IS NULL AND m.last_at >= :since LIMIT 1"
        ),
        {"n": node_id, "since": since},
    )
    return cli.first() is not None


async def store(
    factory: async_sessionmaker[AsyncSession],
    res: JobResult,
    at: datetime,
    backoff: Backoff | None = None,
) -> tuple[int, int]:
    """Write one node's results. Returns (numeric samples, state changes written)."""
    checkout = time.monotonic()
    async with factory() as db:
        await db.connection()
        sql_started = time.monotonic()
        res.sql_started_at = datetime.now(UTC)
        res.pool_ms = (sql_started - checkout) * 1000
        # a reading is dated when it was asked: nothing it says is newer than that (ADR-091).
        # ``at`` stays the time of this write (last_polled_at).
        read_at = res.started_at or at
        current = await db.get(Node, res.node_id)
        if (
            current is not None
            and res.destination is not None
            and destination_of(current) != res.destination
        ):
            # the node's address or credential changed while this job waited or ran: what it read
            # belongs to the old configuration and must not become the new node's series or state
            log.info("poll_result_discarded_stale_destination", node_id=res.node_id)
            return 0, 0
        await series.write_samples(db, read_at, res.numeric)
        previous = await series.last_status(db, [s[0] for s in res.states])
        changed = [(i, name) for i, _m, _metric, name in res.states if previous.get(i) != name]
        await series.write_status(db, read_at, changed)
        await notify(db, "poller_round", str(res.node_id))  # wakes the alert evaluator on commit
        node = await db.get(Node, res.node_id)
        if node is not None and res.kind == "snmp":  # a CLI read says nothing of the node's state
            failed = (
                await db.execute(
                    select(NodeStage.node_id).where(
                        NodeStage.node_id == res.node_id, NodeStage.status == "failed"
                    )
                )
            ).first() is not None
            silent_before = node.mon_fail_count
            await apply_status(
                db,
                node,
                answered=res.answered,
                ticks=res.uptime_ticks,
                unmonitored=not res.configured,
                stage_failed=failed,
                failure_kind=res.failure_kind,
            )
            if backoff is not None and res.configured:
                await _apply_backoff(db, node, res, backoff, silent_before)
        slots = {}
        through = datetime.now(UTC)
        for item in res.schedule:
            if item.interval_s > 0:
                slot, skipped = advance_slot(
                    item.due_at or res.started_at or at,
                    through - timedelta(seconds=item.offset_s),
                    item.interval_s,
                )
                if res.backoff_gap > 1:  # still on the nominal grid: whole intervals ahead
                    slot = push_slot(slot, item.interval_s, res.backoff_gap)
                slots[item.monitored_id] = slot
                next_due = slot + timedelta(seconds=item.interval_s)
                if res.next_due_at is None or next_due < res.next_due_at:
                    res.next_due_at = next_due
                res.coalesced += skipped
        await series.update_last(db, at, res.last, poll_slots=slots, read_at=read_at)
        await db.flush()
        commit_started = time.monotonic()
        res.sql_ms = (commit_started - sql_started) * 1000
        await db.commit()
        res.commit_ms = (time.monotonic() - commit_started) * 1000
        res.sql_committed_at = datetime.now(UTC)
    return len(res.numeric), len(changed)


async def _apply_backoff(
    db: AsyncSession, node: Node, res: JobResult, policy: Backoff, silent_before: int
) -> None:
    """Classify the target after this read and stretch its gap if it is persistently silent."""
    fails = node.mon_fail_count
    now = datetime.now(UTC)
    near = not res.answered and fails >= policy.after
    state = classify(
        answered=res.answered,
        failure_kind=res.failure_kind,
        fail_count=fails,
        policy=policy,
        alive_elsewhere=await alive_elsewhere(db, node.id, now) if near else False,
    )
    res.availability = state.value
    res.backoff_gap = gap_cycles(str(node.mgmt_ip), state, fails, policy)
    if state is Availability.UNREACHABLE and fails == policy.after:
        await emit(
            db, "poller_backoff",
            f"{node.label}: sin respuesta SNMP persistente; se espacian las lecturas "
            f"hasta {policy.max_cycles} ciclos",
            node_id=node.id, severity="warn",
            data={"state": state.value, "silent_reads": fails},
        )  # fmt: skip
    elif res.answered and silent_before >= policy.after:
        await emit(
            db, "poller_backoff", f"{node.label}: vuelve a responder; cadencia normal",
            node_id=node.id, data={"state": state.value, "silent_reads": silent_before},
        )  # fmt: skip


async def run_job(
    factory: async_sessionmaker[AsyncSession],
    job: NodeJob,
    reader: Reader,
    baselines: Baselines,
    *,
    queued_at: float,
    backoff: Backoff | None = None,
) -> JobResult:
    started = time.monotonic()
    job.trace.started_at = datetime.now(UTC)
    reading = await reader(job)
    read_finished = time.monotonic()
    res = interpret(job, reading, baselines, time.time())
    persist_started = time.monotonic()
    res.duration_ms = int((persist_started - started) * 1000)
    res.queue_ms = (started - queued_at) * 1000
    res.read_ms = (read_finished - started) * 1000
    res.process_ms = (persist_started - read_finished) * 1000
    res.schedule = job.items
    res.started_at = job.trace.started_at
    await store(factory, res, datetime.now(UTC), backoff if job.kind == "snmp" else None)
    job.trace.completed = True
    finished = time.monotonic()
    res.persist_ms = (finished - persist_started) * 1000
    res.wall_ms = (finished - queued_at) * 1000
    return res


def split_chunks(items: Sequence[PollItem], size: int = PDU_SIZE) -> list[list[PollItem]]:
    return [list(items[i : i + size]) for i in range(0, len(items), size)]
