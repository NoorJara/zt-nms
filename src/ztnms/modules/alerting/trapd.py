"""The trap pipeline and the UDP receiver (ADR-036 D3).

``TrapPipeline.process`` is the whole logic and takes already-received datagrams, so it is tested
without sockets. ``serve`` wires it to a UDP socket: the socket callback only queues bytes (it never
touches the database), a consumer drains the queue in batches. Untrusted traffic (unknown source,
wrong community, garbage) is recorded as events but rate limited; the community string is never
stored."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import socket
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from typing import Any

from sqlalchemy import and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import alert_closure
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.logging import get_logger
from ztnms.core.models import Alert, CatalogItem, Node, NodeComponent, SnmpCredential, SystemStat
from ztnms.modules.alerting import (
    link_port,
    loop_incidents,
    loop_signals,
    service,
    trap_engine,
    traps,
)
from ztnms.modules.alerting import trap_rules as operator_rules
from ztnms.modules.alerting.evaluator import item_key

log = get_logger("ztnms.trapd")
FLUSH_S = 5.0
HEARTBEAT_S = 15.0  # sign of life for the self-health (ADR-113)
FAILURE_MEMORY_S = 300.0  # datagrams lost to a failure keep being told at least this long
BATCH = 500
RCVBUF = 8 * 1024 * 1024
MAX_DEDUP = 24000
PRUNE_KNOWN_S = 600.0  # how often the names and sites of deleted nodes are dropped
LOSS_BUCKET_S = 30  # recent losses are told grouped by this many seconds
# the counters one datagram moves, restored when its attempt is not stored
ATTEMPT_COUNTERS = (
    "trusted", "rejected", "unknown_source", "duplicates", "events", "stored",
    "alerts_opened", "alerts_resolved",
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Datagram:
    data: bytes
    ip: str
    port: int
    at: float
    admitted: bool = False


@dataclass(frozen=True, slots=True)
class Followup:
    """What is left to do with a stored trap: its loop correlation and the operator's rules."""

    event_id: int
    at: datetime
    seen: float  # receiver clock of the latest attempt
    loop: tuple[str, int] | None = None  # scope, site
    rules: operator_rules.Event | None = None


class FollowupError(Exception):
    """Something that follows storing a trap failed: the whole datagram is tried again."""


@dataclass(slots=True)
class DedupEntry:
    first: float
    count: int
    node_id: int
    trap_oid: str
    name: str | None


@dataclass(slots=True)
class Stats:
    received: int = 0
    queue_dropped: int = 0
    oversized: int = 0  # not a trap we accept: says nothing about the queue
    trusted: int = 0
    rejected: int = 0
    duplicates: int = 0
    ingress_dropped: int = 0
    alerts_opened: int = 0
    alerts_resolved: int = 0
    events: int = 0
    stored: int = 0  # traps from a node we accept whose event is in the database
    unknown_source: int = 0  # traps from an address that is not a node: not correlated
    last_at: float = 0.0  # when the last datagram arrived (epoch seconds)


@dataclass(slots=True)
class BatchOutput:
    responses: list[tuple[tuple[str, int], bytes]] = field(default_factory=list)


def _count(value: object) -> int:
    """A counter read back from the database: a plain positive integer, bounded, or nothing."""
    return min(value, 10**9) if type(value) is int and value > 0 else 0


class TrapPipeline:
    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.factory = factory
        self.settings = settings
        self.clock = clock
        self.labels: dict[int, str] = {}
        self.sites: dict[int, int] = {}
        self.known_pruned_at = clock()
        self.dedup: dict[tuple[int, str], DedupEntry] = {}
        self.link_state: dict[tuple[int, int], tuple[str, float]] = {}
        self.limiter = traps.Limiter(
            settings.trap_rejected_per_source_min, settings.trap_rejected_global_min
        )
        self.ingress = traps.Limiter(
            settings.trap_ingress_per_source_min, settings.trap_ingress_global_min
        )
        self.loop_profiles = loop_signals.profiles(settings.loop_trap_profiles)
        self.rules: list[operator_rules.Rule] = []  # the operator's, read once per batch
        # (node, request id, uptime, signature) -> when: a retransmission is the same reception
        self.received: dict[tuple[int, int, int | None, str], float] = {}
        # stored traps whose follow-up failed: a retransmission completes it, nothing twice
        self.unapplied: dict[tuple[int, int, int | None, str], Followup] = {}
        # what the datagram being processed changed in memory, to take back if it is not stored
        self._undo: list[Callable[[], None]] = []
        self.stats = Stats()
        self.started = clock()
        # datagrams lost because processing or storing them failed: those not yet followed by a
        # batch stored whole, and (when, how many) of the last FAILURE_MEMORY_S
        self.unrecovered = 0
        self.losses: deque[tuple[float, int]] = deque()
        self.proved = False  # this process stored a whole batch with a trap in it
        self._not_stored = 0
        self.loss_at = self.started
        self.reported_drops = 0

    # --- sender --------------------------------------------------------------------------------

    async def _sender(self, db: AsyncSession, ip: str) -> tuple[int | None, str | None]:
        """The node behind ``ip`` and the only community it may use right now: the one of the
        SNMP profile that applies to that node, if marked "for traps". Read for every datagram, so
        a change to the node or to the profile counts from the next trap on."""
        try:
            ipaddress.ip_address(ip.split("%")[0])
        except ValueError:
            return None, None
        if "%" in ip:  # a link-local address with a zone is never a management address
            return None, None
        row = (
            await db.execute(
                select(
                    Node.id,
                    # the operator's name first, then the discovered one (ADR-068)
                    func.coalesce(Node.display_name, Node.sys_name),
                    Node.site_id,
                    SnmpCredential,
                )
                .outerjoin(
                    SnmpCredential,
                    and_(
                        SnmpCredential.id == inv.applied_credential_id(),
                        SnmpCredential.use_for_traps.is_(True),
                        SnmpCredential.version == "v2c",
                    ),
                )
                .where(Node.mgmt_ip == ip, Node.origin != "internal")
                .execution_options(populate_existing=True)
            )
        ).first()
        if row is None:
            return None, None
        node_id, name, site, cred = row
        self.labels[node_id] = name or ip
        self.sites[node_id] = site
        await self._forget_deleted_nodes(db)
        if cred is None:
            return node_id, None
        try:
            box = SecretBox(self.settings.secret_key)
            return node_id, inv.decrypt_profile(box, cred).community
        except CryptoError:
            return node_id, None

    # --- one batch -------------------------------------------------------------------------------

    async def process(self, batch: list[Datagram]) -> BatchOutput:
        out = BatchOutput()
        if not batch:
            return out
        lost, stored = self._not_stored, self.stats.stored
        try:
            await self._process(batch, out)
        except Exception:
            self._failed(len(batch))
            raise
        if self._not_stored > lost:  # whatever else the batch stored does not make up for it
            self._failed(self._not_stored - lost)
        elif self.stats.stored > stored:  # a trap was stored and none lost: it works again
            self.unrecovered = 0
            self.proved = True
        return out

    def _failed(self, count: int) -> None:
        self.unrecovered += count
        self.losses.append((self.clock(), count))

    def recent_losses(self) -> list[list[float]]:
        """The losses of the last minutes, as few (when, how many) pairs, for the sign of life."""
        limit = self.clock() - FAILURE_MEMORY_S
        buckets: dict[int, tuple[float, int]] = {}
        for at, count in self.losses:
            if at >= limit:
                key = int(at // LOSS_BUCKET_S)
                last, total = buckets.get(key, (at, 0))
                buckets[key] = (max(last, at), total + count)
        return [[round(at, 1), count] for at, count in buckets.values()]

    def inherit(self, data: object) -> None:
        """Take over what the last receiver's sign of life left counted, on top of what this one
        has lost meanwhile. What was settled stays settled: only its recent losses come back, and
        they age as they would have. Anything unreadable in the row counts as nothing."""
        if not isinstance(data, dict):
            return
        if not self.proved:  # a whole batch stored here already settles the old ones
            self.unrecovered += _count(data.get("unrecovered"))
        now = self.clock()
        recent = data.get("recent")
        old: list[tuple[float, int]] = []
        for pair in recent[:64] if isinstance(recent, list) else []:
            if not (isinstance(pair, list) and len(pair) == 2):
                continue
            at, count = pair[0], _count(pair[1])
            if type(at) in (int, float) and now - FAILURE_MEMORY_S <= at <= now + 60 and count:
                old.append((min(float(at), now), count))
        self.losses = deque(sorted([*old, *self.losses]))

    @property
    def failing(self) -> int:
        """Datagrams lost to failures that are still worth telling: recent ones, and any that
        nothing stored afterwards shows to be over (silence proves nothing)."""
        limit = self.clock() - FAILURE_MEMORY_S
        while self.losses and self.losses[0][0] < limit:
            self.losses.popleft()
        return max(self.unrecovered, sum(count for _, count in self.losses))

    async def _process(self, batch: list[Datagram], out: BatchOutput) -> None:
        index = await self._mib_index()
        async with self.factory() as db:
            try:
                async with db.begin_nested():
                    self.rules = await trap_engine.active_rules(db)
            except Exception as exc:  # rules are an addition: traps are recorded regardless
                self.rules = []
                log.warning("trap_rules_unavailable", error=type(exc).__name__)
            stored: list[Callable[[], None]] = []
            for dg in batch:
                self.stats.received += 1
                self.stats.last_at = self.clock()
                stored += await self._isolated(db, dg, index, out)
            try:
                await db.commit()
            except Exception:  # nothing was stored: forget it, so a retransmission counts
                self.loss_at = self.clock()
                self._take_back(stored)
                raise

    async def _isolated(
        self, db: AsyncSession, dg: Datagram, index: Any, out: BatchOutput
    ) -> list[Callable[[], None]]:
        """One datagram in its own savepoint, tried twice (a lock conflict passes): its failure
        loses neither the batch nor, unnoticed, itself. Nothing of a failed attempt stays: no
        row, no inform acknowledgement and no memory that would hide a retransmission. If only
        what follows storing it fails again, the trap and its link alarm are kept (``_one``)."""
        for attempt in (1, 2):
            self._undo = []
            answered = len(out.responses)
            counters = {name: getattr(self.stats, name) for name in ATTEMPT_COUNTERS}
            try:
                async with db.begin_nested():
                    await self._one(db, dg, index, out, last=attempt == 2)
                return self._undo
            except Exception as exc:  # one bad datagram must never stop the batch
                self._take_back(self._undo)
                del out.responses[answered:]
                for name, value in counters.items():
                    setattr(self.stats, name, value)
                if attempt == 2:
                    self.loss_at = self.clock()
                    self._not_stored += 1
                    log.warning("trap_failed", error=type(exc).__name__)
        return []

    @staticmethod
    def _take_back(changes: list[Callable[[], None]]) -> None:
        for undo in reversed(changes):
            undo()

    def _remember(self, memory: dict[Any, Any], key: object) -> None:
        """Called before changing ``memory[key]``."""
        if key in memory:
            old = memory[key]
            self._undo.append(lambda: memory.__setitem__(key, old))
        else:
            self._undo.append(lambda: memory.pop(key, None))

    async def _mib_index(self) -> Any:
        try:
            from ztnms.modules.mibdb.resolver import get_index

            async with self.factory() as db:
                return await get_index(db)
        except Exception:  # the module or its tables may be absent: names are optional
            return None

    @staticmethod
    def _name(index: Any, oid: str | None) -> str | None:
        if index is None or not oid:
            return None
        try:
            return str(index.resolve(oid).label)
        except Exception:
            return None

    async def _forget_deleted_nodes(self, db: AsyncSession) -> None:
        """Names and sites are kept per node that sent a trap. Every ``PRUNE_KNOWN_S`` the ones of
        nodes that no longer exist are dropped, so deleting nodes cannot grow them for ever."""
        now = self.clock()
        if now - self.known_pruned_at < PRUNE_KNOWN_S:
            return
        self.known_pruned_at = now
        ids = list(self.labels.keys() | self.sites.keys())
        if not ids:
            return
        alive = set((await db.execute(select(Node.id).where(Node.id.in_(ids)))).scalars())
        for node_id in set(ids) - alive:
            self.labels.pop(node_id, None)
            self.sites.pop(node_id, None)

    async def _reject(
        self, db: AsyncSession, dg: Datagram, reason: str, node_id: int | None, detail: str = ""
    ) -> None:
        self.stats.rejected += 1
        if reason == "unknown_source":
            self.stats.unknown_source += 1
        minute = int(dg.at // 60)
        if not self.limiter.allow(f"{reason}:{dg.ip}", minute):
            return
        text_reason = {
            "invalid_community": "community no aceptada",
            "unknown_source": "origen desconocido",
            "malformed": "datagrama inválido",
            "unsupported_version": "versión SNMP no soportada (solo v2c)",
            "not_a_trap": "no es un trap",
        }.get(reason, reason)
        await service.log_event(
            db,
            "trap_rejected",
            f"Trap rechazado ({text_reason}) desde {dg.ip}",
            node_id=node_id,
            severity="info",
            payload={"reason": reason, "source": dg.ip, "detail": detail[:100]},
        )
        self.stats.events += 1

    def admit(self, ip: str) -> bool:
        now = self.clock()
        if not self.ingress.allow(ip, int(now // 60)):
            self.stats.ingress_dropped += 1
            self.loss_at = now
            return False
        return True

    async def _follow(self, db: AsyncSession, todo: Followup) -> Followup | None:
        """Run the loop correlation and the operator's rules, each in its own savepoint. Returns
        what failed (None: all done)."""
        loop, event = None, None
        if todo.loop is not None:
            scope, site = todo.loop
            try:
                async with db.begin_nested():
                    await loop_incidents.feed(
                        db, scope=scope, site=site, event_id=todo.event_id, at=todo.at
                    )
            except Exception as exc:
                loop = todo.loop
                log.warning("loop_correlation_failed", error=type(exc).__name__)
        if todo.rules is not None:
            try:
                async with db.begin_nested():
                    # none loaded: read them here, so a failure to read them stays pending
                    done = await trap_engine.apply(db, todo.rules, self.rules or None)
            except Exception as exc:
                event = todo.rules
                log.warning("trap_rule_failed", error=type(exc).__name__)
            else:
                for _, outcome in done:
                    if outcome == "opened":
                        self.stats.alerts_opened += 1
                    elif outcome == "resolved":
                        self.stats.alerts_resolved += 1
        if loop is None and event is None:
            return None
        return replace(todo, seen=self.clock(), loop=loop, rules=event)

    def _leave_pending(
        self, sent: tuple[int, int, int | None, str], left: Followup, out: BatchOutput, acks: int
    ) -> None:
        """Not complete: no acknowledgement, and a retransmission finishes what is missing."""
        del out.responses[acks:]
        self.loss_at = left.seen
        if len(self.unapplied) >= MAX_DEDUP and sent not in self.unapplied:
            self.unapplied.pop(next(iter(self.unapplied)))
        self._remember(self.unapplied, sent)
        self.unapplied[sent] = left

    async def _one(
        self, db: AsyncSession, dg: Datagram, index: Any, out: BatchOutput, *, last: bool
    ) -> None:
        now = self.clock()
        acks = len(out.responses)
        if not dg.admitted and not self.admit(dg.ip):
            return
        node_id, community = await self._sender(db, dg.ip)
        try:
            d = traps.decode(dg.data)
        except traps.TrapError as exc:
            await self._reject(db, dg, exc.kind, node_id, str(exc))
            return
        if node_id is None:
            await self._reject(db, dg, "unknown_source", None)
            return
        if community is None or d.community != community:
            await self._reject(db, dg, "invalid_community", node_id)
            return
        self.stats.trusted += 1
        if d.inform:
            rsp = traps.inform_response(dg.data)
            if rsp is not None:
                out.responses.append(((dg.ip, dg.port), rsp))
        sig = traps.signature(d)
        key = (node_id, sig)
        sent = (node_id, d.request_id, d.uptime, sig)
        window = self.settings.trap_dedup_s
        todo = self.unapplied.get(sent)
        if todo is not None and now - todo.seen < max(window, 60):
            # already stored: only what failed is run again, never its event or its link alarm
            left = await self._follow(db, todo)
            if left is None:
                self._remember(self.unapplied, sent)
                del self.unapplied[sent]
            elif not last:
                raise FollowupError
            else:
                self._leave_pending(sent, left, out, acks)
            self.stats.duplicates += 1
            return
        link_key = None
        transition = False
        if d.trap_oid in {traps.LINK_DOWN, traps.LINK_UP} and (port := traps.interface_index(d)):
            link_key = (node_id, port)
            previous = self.link_state.get(link_key)
            transition = bool(previous and dg.at > previous[1] and d.trap_oid != previous[0])
        entry = self.dedup.get(key)
        # A trap a rule watches counts every time the device sends it: identical content is not
        # the same reception. Only a retransmission (same request id and uptime) is skipped. The
        # same holds for a linkDown, which may be a new fall with identical content.
        watched = (d.trap_oid or "") in trap_engine.watched_oids(self.rules)
        down = link_key is not None and d.trap_oid == traps.LINK_DOWN
        if watched or down:
            seen = self.received.get(sent)
            if seen is not None and now - seen < max(window, 60):
                self.stats.duplicates += 1
                return
            if len(self.received) >= MAX_DEDUP:
                self.received.pop(next(iter(self.received)))
            self._remember(self.received, sent)
            self.received[sent] = now
        new_fall = False
        if (
            not watched
            and entry is not None
            and window
            and now - entry.first < window
            and not transition
        ):
            if (
                link_key is None
                or not down
                or await self._fell_again(
                    db, node_id, link_key[1], datetime.fromtimestamp(dg.at, UTC)
                )
            ):
                self._undo.append(partial(setattr, entry, "count", entry.count))
                entry.count += 1
                self.stats.duplicates += 1
                return
            new_fall = True  # nothing stands for this port any more: it fell again
        name = self._name(index, d.trap_oid)
        if len(self.dedup) >= MAX_DEDUP and key not in self.dedup:
            self.dedup.pop(next(iter(self.dedup)))
            self.loss_at = now
        if entry is None or not (transition or new_fall):
            self._remember(self.dedup, key)
            self.dedup[key] = DedupEntry(now, 0, node_id, d.trap_oid or "", name)
        if link_key and dg.at >= self.link_state.get(link_key, ("", 0))[1]:
            if len(self.link_state) >= MAX_DEDUP and link_key not in self.link_state:
                del self.link_state[next(iter(self.link_state))]
            self._remember(self.link_state, link_key)
            self.link_state[link_key] = (d.trap_oid or "", dg.at)
        label = self.labels.get(node_id, dg.ip)
        varbinds = [
            {
                "oid": v.oid,
                "name": self._name(index, v.oid),
                "value": v.value,
                "type": v.kind,
                **({"hex": v.octets_hex} if v.octets_hex else {}),
            }
            for v in d.varbinds
        ]
        at = loop_incidents.timestamp(min(dg.at, now))
        # Out-of-order datagrams retain their arrival time. Missing context never creates a site.
        signal = loop_signals.normalize(d, self.loop_profiles)
        site = self.sites.get(node_id)
        if signal is not None and site is not None:
            signal["scope"] = loop_incidents.key(site, signal["vlan"])
            signal["node_label"] = label
            signal["oid"] = d.trap_oid
        event_id = await service.log_event(
            db,
            "trap",
            f"{name or d.trap_oid or 'trap'} desde {label}",
            node_id=node_id,
            severity=traps.SEVERITY.get(d.trap_oid or "", "info"),
            payload={
                "trap_oid": d.trap_oid,
                "trap_name": name,
                "source": dg.ip,
                "uptime": d.uptime,
                "inform": d.inform,
                "varbinds": varbinds,
                **({"loop": signal} if signal is not None else {}),
            },
            at=at,
        )
        self.stats.events += 1
        self.stats.stored += 1  # not a rejection, which is stored by any receiver in any state
        todo = Followup(
            event_id,
            at,
            now,
            loop=(signal["scope"], site) if signal is not None and site is not None else None,
            rules=operator_rules.Event(
                event_id, at, node_id, site, d.trap_oid or "", varbinds, label
            )
            if watched
            else None,
        )
        left = await self._follow(db, todo)
        if left is not None:
            if not last:
                raise FollowupError
            self._leave_pending(sent, left, out, acks)
        if d.trap_oid in (traps.LINK_DOWN, traps.LINK_UP):
            await self._link(db, d, node_id, label, datetime.fromtimestamp(dg.at, UTC))

    async def _standing(
        self, db: AsyncSession, node_id: int, ifindex: int
    ) -> tuple[NodeComponent | None, str, list[Alert]]:
        """The port the catalog gives this ifIndex today, its name and every open link alert of
        the ifIndex, locked until the batch commits (the evaluator re-reads before closing)."""
        found = await link_port.interfaces(db, node_id, str(ifindex))
        comp = found[0] if len(found) == 1 else None
        name = comp.key if comp else link_port.unnamed(ifindex)
        base = f"trap:{node_id}:link:{ifindex}"
        rows = await db.scalars(
            select(Alert)
            .where(
                (Alert.dedup_key == base) | Alert.dedup_key.startswith(f"{base}:"),
                Alert.state.in_(service.OPEN_STATES),
            )
            .order_by(Alert.id)
            .with_for_update()
        )
        return comp, name, list(rows)

    async def _covered(
        self, db: AsyncSession, node_id: int, ifindex: int, comp: NodeComponent | None
    ) -> bool:
        """Is the poller already alerting this interface?"""
        if comp is None:
            return False
        items = await db.scalars(
            select(CatalogItem.id).where(
                CatalogItem.node_id == node_id,
                CatalogItem.component_id == comp.id,
                CatalogItem.metric_key == link_port.METRIC,
                CatalogItem.gone_at.is_(None),
            )
        )
        for item in items:
            if await service.get_open(db, item_key(item, link_port.METRIC)):
                return True
        return False

    async def _fell_again(self, db: AsyncSession, node_id: int, ifindex: int, at: datetime) -> bool:
        """A linkDown that repeats one inside the de-duplication window: True when an open alert
        already stands for that port (it groups the repetition and moves its time)."""
        comp, name, standing = await self._standing(db, node_id, ifindex)
        mine = [a for a in standing if a.detail.get("interface") == name]
        for alert in mine:
            self._seen_down(alert, at)
        return bool(mine) or await self._covered(db, node_id, ifindex, comp)

    @staticmethod
    def _seen_down(alert: Alert, at: datetime) -> None:
        if at >= link_port.down_at(alert):
            alert.detail = {**alert.detail, "down_at": at.isoformat()}
        alert.last_seen_at = max(alert.last_seen_at, at)

    async def _link(
        self,
        db: AsyncSession,
        d: traps.Decoded,
        node_id: int,
        label: str,
        at: datetime | None = None,
    ) -> None:
        """linkDown opens an alert, linkUp closes it (unless the poller already covers it)."""
        ifindex = traps.interface_index(d)
        if ifindex is None:
            return
        at = at or datetime.now(UTC)
        comp, name, standing = await self._standing(db, node_id, ifindex)
        mine = [a for a in standing if a.detail.get("interface") == name]
        if d.trap_oid == traps.LINK_UP:
            # a linkUp of the ifIndex says nothing about an interface that no longer has it. An
            # alert opened before the catalog knew the interface only ever had the ifIndex, so
            # the device's own linkUp for that ifIndex closes it too (as a notice, ADR-091)
            known_by_index = [
                a for a in standing if a.detail.get("interface") == link_port.unnamed(ifindex)
            ]
            for alert in {a.id: a for a in (*mine, *known_by_index)}.values():
                await service.resolve(db, alert, by="auto", reason=alert_closure.LINK_UP)
                self.stats.alerts_resolved += 1
            return
        if mine:  # down again while open: the same incident, and a later time to read past
            for alert in mine:
                self._seen_down(alert, at)
            return
        if await self._covered(db, node_id, ifindex, comp):
            return  # the poller already alerts this interface: do not double-alert
        base = f"trap:{node_id}:link:{ifindex}"
        taken = any(a.dedup_key == base for a in standing)  # by an interface that had the index
        opened = await service.open_alert(
            db,
            dedup_key=f"{base}:{comp.id if comp else 'unknown'}" if taken else base,
            source="trap",
            severity="critical",
            title=f"Trap linkDown — {label} {name}",
            node_id=node_id,
            detail={
                "trap": "linkDown",
                "ifindex": ifindex,
                "interface": name,
                "component_id": comp.id if comp else None,
                "down_at": at.isoformat(),
            },
        )
        if opened is not None:
            self.stats.alerts_opened += 1

    # --- periodic --------------------------------------------------------------------------

    async def write_stats(self, *, listening: bool = True, stalled_s: float = 0.0) -> None:
        """One row of counters per minute for the self-health collector (another process): the
        receiver's sign of life, whether or not any trap arrived."""
        s = self.stats
        async with self.factory() as db:
            db.add(
                SystemStat(
                    source="trapd",
                    data={
                        "started_at": self.started,
                        "received": s.received,
                        "trusted": s.trusted,
                        "rejected": s.rejected,
                        "duplicates": s.duplicates,
                        "unknown_source": s.unknown_source,
                        "queue_dropped": s.queue_dropped,
                        "ingress_dropped": s.ingress_dropped,
                        "last_trap_at": s.last_at or None,
                        "listening": listening,
                        "stalled_s": round(stalled_s, 1),
                        "failing": self.failing,
                        "unrecovered": self.unrecovered,
                        "recent": self.recent_losses(),
                    },
                )
            )
            await db.execute(text("DELETE FROM system_stat WHERE at < now() - interval '7 days'"))
            await db.commit()

    async def flush(self) -> int:
        """Close expired de-dup windows: repeated traps become ONE summary event."""
        now = self.clock()
        window = self.settings.trap_dedup_s
        expired = [k for k, e in self.dedup.items() if now - e.first >= window]
        written = 0
        suppressed = self.limiter.take_suppressed()
        ingress = self.ingress.take_suppressed()
        if self.stats.queue_dropped != self.reported_drops:
            self.loss_at = now
            self.reported_drops = self.stats.queue_dropped
        async with self.factory() as db:
            for k in expired:
                e = self.dedup.pop(k)
                if e.count:
                    await service.log_event(
                        db,
                        "trap_repeat",
                        f"{e.name or e.trap_oid}: repetido {e.count} veces "
                        f"en {int(now - e.first)} s",
                        node_id=e.node_id,
                        severity="info",
                        payload={"trap_oid": e.trap_oid, "count": e.count},
                    )
                    written += 1
            if suppressed:
                await service.log_event(
                    db,
                    "trap_rejected",
                    f"{suppressed} traps rechazados más no registrados (límite por minuto)",
                    severity="info",
                    payload={"reason": "rate_limited", "suppressed": suppressed},
                )
                written += 1
            if ingress:
                await service.log_event(
                    db,
                    "trap_rejected",
                    f"{ingress} datagramas omitidos por el límite de entrada",
                    payload={"reason": "ingress_rate_limited", "suppressed": ingress},
                )
                written += 1
            await loop_incidents.settle(
                db,
                now=loop_incidents.timestamp(now),
                loss_at=loop_incidents.timestamp(self.loss_at),
            )
            await db.commit()
        return written


class TrapProtocol(asyncio.DatagramProtocol):
    """Queues datagrams and nothing else: no parsing, no database, no blocking."""

    def __init__(self, queue: asyncio.Queue[Datagram], pipeline: TrapPipeline) -> None:
        self.queue = queue
        self.pipeline = pipeline
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if not self.pipeline.admit(addr[0]):
            return
        if len(data) > traps.MAX_DATAGRAM:
            self.pipeline.stats.oversized += 1
            self.pipeline.loss_at = self.pipeline.clock()
            return
        try:
            self.queue.put_nowait(Datagram(data, addr[0], addr[1], time.time(), admitted=True))
        except asyncio.QueueFull:
            self.pipeline.stats.queue_dropped += 1


def make_socket(bind: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    with contextlib.suppress(OSError):  # a bigger buffer absorbs bursts (kernel cap: rmem_max)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RCVBUF)
    sock.bind((bind, port))
    sock.setblocking(False)
    return sock


class Server:
    """A pipeline plus its socket and consumer tasks (the ``zt-trapd`` process, and the tests)."""

    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        port: int | None = None,
    ) -> None:
        self.settings = settings
        self.pipeline = TrapPipeline(factory, settings)
        self.queue: asyncio.Queue[Datagram] = asyncio.Queue(maxsize=settings.trap_queue_max)
        self.port = port if port is not None else settings.trap_port
        self.transport: asyncio.DatagramTransport | None = None
        self.protocol: TrapProtocol | None = None
        self.tasks: list[asyncio.Task[None]] = []
        self.bound_port = 0
        self.busy = 0  # batches being processed right now
        self.busy_since = 0.0  # when the current batch was taken (monotonic)
        self.inherited = False  # the last receiver's losses were read
        self._told = (0, 0)  # the losses (recent, unsettled) the last sign of life carried

    async def _inherit_losses(self) -> bool:
        """A restart is no proof that traps stopped being lost: take over what the last receiver
        told it still counted. False: it could not be read, and no sign of life goes out until it
        can."""
        try:
            async with self.pipeline.factory() as db:
                data = (
                    await db.execute(
                        text(
                            "SELECT data FROM system_stat WHERE source = 'trapd' "
                            "ORDER BY at DESC LIMIT 1"
                        )
                    )
                ).scalar_one_or_none()
        except Exception as exc:
            log.warning("trap_losses_unread", error=type(exc).__name__)
            return False
        self.pipeline.inherit(data)
        return True

    async def start(self, bind: str | None = None) -> None:
        loop = asyncio.get_running_loop()
        self.inherited = await self._inherit_losses()
        sock = make_socket(bind or self.settings.trap_bind, self.port)
        self.bound_port = sock.getsockname()[1]
        self.transport, self.protocol = await loop.create_datagram_endpoint(
            lambda: TrapProtocol(self.queue, self.pipeline), sock=sock
        )
        self.tasks = [
            asyncio.create_task(self._consume()),
            asyncio.create_task(self._ticker()),
        ]

    async def _consume(self) -> None:
        while True:
            first = await self.queue.get()
            batch = [first]
            while len(batch) < BATCH and not self.queue.empty():
                batch.append(self.queue.get_nowait())
            self.busy += 1
            self.busy_since = time.monotonic()
            try:
                out = await self.pipeline.process(batch)
                if self.transport is not None:
                    for addr, data in out.responses:
                        self.transport.sendto(data, addr)
            except Exception as exc:  # keep consuming
                self.pipeline.loss_at = self.pipeline.clock()
                log.warning("trap_batch_failed", error=type(exc).__name__)
            finally:
                self.busy -= 1
            await self._beat_if_losing()

    async def _beat_if_losing(self) -> None:
        """Losses are told at once, not at the next sign of life: a restart in between must not
        take them away."""
        told = (self.pipeline.failing, self.pipeline.unrecovered)
        if told == self._told or not self.inherited:
            return
        try:
            await self.pipeline.write_stats(listening=self.listening, stalled_s=self.stalled_s)
            self._told = told  # read before the write: a later loss is told again
        except Exception as exc:
            log.warning("trap_beat_failed", error=type(exc).__name__)

    @property
    def listening(self) -> bool:
        """The socket is open and something is still taking datagrams off the queue."""
        return (
            self.transport is not None
            and not self.transport.is_closing()
            and bool(self.tasks)
            and not self.tasks[0].done()
        )

    @property
    def stalled_s(self) -> float:
        """How long the batch in hand has been there: a consumer that no longer advances."""
        return time.monotonic() - self.busy_since if self.busy else 0.0

    async def _ticker(self) -> None:
        last_stats: float | None = None  # the first one goes out at once: "I am up"
        last_log = time.monotonic()
        while True:
            try:
                await self.pipeline.flush()
                if not self.inherited:  # no sign of life until the losses could be read
                    self.inherited = await self._inherit_losses()
                if self.inherited and (
                    last_stats is None or time.monotonic() - last_stats >= HEARTBEAT_S
                ):
                    last_stats = time.monotonic()
                    told = (self.pipeline.failing, self.pipeline.unrecovered)
                    await self.pipeline.write_stats(
                        listening=self.listening, stalled_s=self.stalled_s
                    )
                    self._told = told
                if time.monotonic() - last_log >= 60:
                    last_log = time.monotonic()
                    s = self.pipeline.stats
                    log.info(
                        "trapd_stats",
                        received=s.received,
                        trusted=s.trusted,
                        rejected=s.rejected,
                        duplicates=s.duplicates,
                        queue_dropped=s.queue_dropped,
                        queued=self.queue.qsize(),
                    )
            except Exception as exc:
                log.warning("trap_tick_failed", error=type(exc).__name__)
            await asyncio.sleep(FLUSH_S)

    async def drain(self, timeout_s: float = 30.0) -> None:
        """Wait until everything received so far was processed (tests)."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.queue.empty() and self.busy == 0:
                await asyncio.sleep(0.15)
                if self.queue.empty() and self.busy == 0:
                    return
            await asyncio.sleep(0.05)

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        if self.transport is not None:
            self.transport.close()
