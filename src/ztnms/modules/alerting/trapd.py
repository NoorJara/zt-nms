"""The trap pipeline and the UDP receiver (ADR-036 D3).

``TrapPipeline.process`` is the whole logic and takes already-received datagrams, so it is tested
without sockets. ``serve`` wires it to a UDP socket: the socket callback only queues bytes (it never
touches the database), a consumer drains the queue in batches. Untrusted traffic (unknown source,
wrong community, garbage) is recorded as events but rate limited; the community string is never
stored."""

from __future__ import annotations

import asyncio
import contextlib
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.logging import get_logger
from ztnms.core.models import Node, NodeComponent, SnmpCredential, SystemStat
from ztnms.modules.alerting import service, traps
from ztnms.modules.alerting.evaluator import item_key

log = get_logger("ztnms.trapd")
REFRESH_S = 30.0
FLUSH_S = 5.0
BATCH = 500
RCVBUF = 8 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Datagram:
    data: bytes
    ip: str
    port: int
    at: float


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
    trusted: int = 0
    rejected: int = 0
    duplicates: int = 0
    alerts_opened: int = 0
    alerts_resolved: int = 0
    events: int = 0
    unknown_source: int = 0  # traps from an address that is not a node: not correlated
    last_at: float = 0.0  # when the last datagram arrived (epoch seconds)


@dataclass(slots=True)
class BatchOutput:
    responses: list[tuple[tuple[str, int], bytes]] = field(default_factory=list)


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
        self.communities: set[str] = set()
        self.nodes: dict[str, int] = {}  # source IP -> node id
        self.labels: dict[int, str] = {}
        self.dedup: dict[tuple[int, str], DedupEntry] = {}
        self.limiter = traps.Limiter(
            settings.trap_rejected_per_source_min, settings.trap_rejected_global_min
        )
        self.stats = Stats()
        self.started = clock()
        self._refreshed = 0.0

    # --- caches --------------------------------------------------------------------------------

    async def refresh(self, force: bool = False) -> None:
        now = self.clock()
        if not force and now - self._refreshed < REFRESH_S:
            return
        self._refreshed = now
        box = SecretBox(self.settings.secret_key)
        async with self.factory() as db:
            creds = (
                await db.execute(
                    select(SnmpCredential).where(
                        SnmpCredential.use_for_traps.is_(True), SnmpCredential.version == "v2c"
                    )
                )
            ).scalars()
            communities: set[str] = set()
            for cred in creds:
                try:
                    community = inv.decrypt_profile(box, cred).community
                except CryptoError:
                    continue
                if community:
                    communities.add(community)
            rows = (await db.execute(select(Node.id, Node.mgmt_ip, Node.sys_name))).all()
        self.communities = communities
        self.nodes = {str(ip): nid for nid, ip, _n in rows}
        self.labels = {nid: (name or str(ip)) for nid, ip, name in rows}

    # --- one batch -------------------------------------------------------------------------------

    async def process(self, batch: list[Datagram]) -> BatchOutput:
        out = BatchOutput()
        if not batch:
            return out
        await self.refresh()
        index = await self._mib_index()
        async with self.factory() as db:
            for dg in batch:
                self.stats.received += 1
                self.stats.last_at = self.clock()
                try:
                    await self._one(db, dg, index, out)
                except Exception as exc:  # one bad datagram must never stop the batch
                    log.warning("trap_failed", error=type(exc).__name__)
            await db.commit()
        return out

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

    async def _one(self, db: AsyncSession, dg: Datagram, index: Any, out: BatchOutput) -> None:
        node_id = self.nodes.get(dg.ip)
        try:
            d = traps.decode(dg.data)
        except traps.TrapError as exc:
            await self._reject(db, dg, exc.kind, node_id, str(exc))
            return
        if node_id is None:
            await self._reject(db, dg, "unknown_source", None)
            return
        if d.community not in self.communities:
            await self._reject(db, dg, "invalid_community", node_id)
            return
        self.stats.trusted += 1
        if d.inform:
            rsp = traps.inform_response(dg.data)
            if rsp is not None:
                out.responses.append(((dg.ip, dg.port), rsp))
        sig = traps.signature(d)
        key = (node_id, sig)
        now = self.clock()
        entry = self.dedup.get(key)
        window = self.settings.trap_dedup_s
        if entry is not None and window and now - entry.first < window:
            entry.count += 1
            self.stats.duplicates += 1
            return
        name = self._name(index, d.trap_oid)
        self.dedup[key] = DedupEntry(now, 0, node_id, d.trap_oid or "", name)
        label = self.labels.get(node_id, dg.ip)
        varbinds = [
            {"oid": v.oid, "name": self._name(index, v.oid), "value": v.value} for v in d.varbinds
        ]
        await service.log_event(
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
            },
            at=None,
        )
        self.stats.events += 1
        if d.trap_oid in (traps.LINK_DOWN, traps.LINK_UP):
            await self._link(db, d, node_id, label)

    async def _link(self, db: AsyncSession, d: traps.Decoded, node_id: int, label: str) -> None:
        """linkDown opens an alert, linkUp closes it (unless the poller already covers it)."""
        ifindex = traps.interface_index(d)
        if ifindex is None:
            return
        comp = (
            await db.execute(
                select(NodeComponent.key).where(
                    NodeComponent.node_id == node_id,
                    NodeComponent.kind == "interface",
                    NodeComponent.snmp_index == str(ifindex),
                    NodeComponent.valid_to.is_(None),
                )
            )
        ).scalar_one_or_none()
        ifname = comp or f"ifIndex {ifindex}"
        key = f"trap:{node_id}:link:{ifindex}"
        if d.trap_oid == traps.LINK_UP:
            alert = await service.get_open(db, key)
            if alert is not None:
                await service.resolve(db, alert, by="auto", reason="llegó el trap linkUp")
                self.stats.alerts_resolved += 1
            return
        # the poller may already be alerting this interface: do not double-alert
        covered = (
            await db.execute(
                text(
                    "SELECT c.id FROM catalog_item c "
                    "JOIN node_component n ON n.id = c.component_id "
                    "WHERE c.node_id = :n AND c.metric_key = 'if.oper_status' "
                    "AND c.gone_at IS NULL AND n.snmp_index = :i LIMIT 1"
                ),
                {"n": node_id, "i": str(ifindex)},
            )
        ).scalar_one_or_none()
        if covered is not None and await service.get_open(db, item_key(covered, "if.oper_status")):
            return
        alert = await service.open_alert(
            db,
            dedup_key=key,
            source="trap",
            severity="critical",
            title=f"Trap linkDown — {label} {ifname}",
            node_id=node_id,
            detail={"trap": "linkDown", "ifindex": ifindex, "interface": ifname},
        )
        if alert is not None:
            self.stats.alerts_opened += 1

    # --- periodic --------------------------------------------------------------------------

    async def write_stats(self) -> None:
        """One row of counters per minute for the self-health collector (another process)."""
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
                        "last_trap_at": s.last_at or None,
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
            await db.commit()
        return written


class TrapProtocol(asyncio.DatagramProtocol):
    """Queues datagrams and nothing else: no parsing, no database, no blocking."""

    def __init__(self, queue: asyncio.Queue[Datagram], stats: Stats) -> None:
        self.queue = queue
        self.stats = stats
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        try:
            self.queue.put_nowait(Datagram(data, addr[0], addr[1], time.time()))
        except asyncio.QueueFull:
            self.stats.queue_dropped += 1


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

    async def start(self, bind: str | None = None) -> None:
        loop = asyncio.get_running_loop()
        await self.pipeline.refresh(force=True)
        sock = make_socket(bind or self.settings.trap_bind, self.port)
        self.bound_port = sock.getsockname()[1]
        self.transport, self.protocol = await loop.create_datagram_endpoint(
            lambda: TrapProtocol(self.queue, self.pipeline.stats), sock=sock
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
            try:
                out = await self.pipeline.process(batch)
                if self.transport is not None:
                    for addr, data in out.responses:
                        self.transport.sendto(data, addr)
            except Exception as exc:  # keep consuming
                log.warning("trap_batch_failed", error=type(exc).__name__)
            finally:
                self.busy -= 1

    async def _ticker(self) -> None:
        last_stats = time.monotonic()
        while True:
            await asyncio.sleep(FLUSH_S)
            try:
                await self.pipeline.flush()
                await self.pipeline.refresh()
                if time.monotonic() - last_stats >= 60:
                    last_stats = time.monotonic()
                    await self.pipeline.write_stats()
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
