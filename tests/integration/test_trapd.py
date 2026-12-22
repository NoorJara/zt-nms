# ruff: noqa: E501
"""M7: the trap receiver against the real database and a real UDP socket on loopback: source and
community checks, de-duplication, link traps opening/closing alerts, informs, garbage, and the burst
(1000 traps in 10 s, >= 99 % received). Traps are sent from 127.0.0.1, so the test node has that IP."""

import asyncio
import importlib.util
import json
import socket
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest
from lab.traps.loopgen import packet
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_session_factory
from ztnms.core.models import Alert, LldpNeighbor, Node, NodeComponent, Policy, Site
from ztnms.modules.alerting import loop_signals, service
from ztnms.modules.alerting.trapd import Datagram, Server, TrapPipeline, TrapProtocol

_spec = importlib.util.spec_from_file_location(
    "trapgen", Path(__file__).parents[2] / "lab" / "traps" / "trapgen.py"
)
assert _spec is not None
assert _spec.loader is not None
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)

SITE = "tt-traps"
COMMUNITY = "zt-trap-lab"
NODE_IP = "127.0.0.1"
LOOP_MAP = json.loads((Path(__file__).parents[2] / "lab/traps/loop_profiles.json").read_text())


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            sites = select(Site.id).where(Site.name.like("tt-%"))
            await db.execute(
                text(
                    "DELETE FROM alert WHERE node_id IN (SELECT id FROM node WHERE site_id IN (SELECT id FROM site WHERE name LIKE 'tt-%')) OR dedup_key LIKE 'trap:%'"
                )
            )
            await db.execute(
                text(
                    "DELETE FROM alert_event WHERE kind LIKE 'trap%' OR node_id IN (SELECT id FROM node WHERE site_id IN (SELECT id FROM site WHERE name LIKE 'tt-%'))"
                )
            )
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name.like("tt-%")))
            await db.execute(text("DELETE FROM snmp_credential WHERE name LIKE 'tt-%'"))
            await db.commit()

    await clean()
    yield f
    await clean()


async def _node(
    fac: async_sessionmaker[AsyncSession], settings: Settings, *, trap_credential: bool = True
) -> int:
    async with fac() as db:
        site = await inv.save_site(db, site=None, name=SITE)
        cred = None
        if trap_credential:
            cred = await inv.save_credential(
                db, SecretBox(settings.secret_key), credential=None, name="tt-trap",
                version=inv.SnmpVersion.V2C, community=COMMUNITY, use_for_traps=True,
            )  # fmt: skip
        node = await inv.create_node(
            db,
            mgmt_ip=NODE_IP,
            site_id=site.id,
            role=inv.NodeRole.PE,
            snmp_credential_id=cred.id if cred else None,
        )
        node.sys_name = "pe-trap"
        db.add(
            NodeComponent(
                node_id=node.id,
                kind="interface",
                key="GigabitEthernet0/0/3",
                snmp_index="3",
                attrs={},
            )
        )
        await db.commit()
        return node.id


def dgram(
    community: str = COMMUNITY,
    ip: str = NODE_IP,
    ifindex: int = 3,
    up: bool = False,
    inform: bool = False,
) -> Datagram:
    trap = gen.STD_TRAPS["linkUp" if up else "linkDown"]
    data = gen.build_v2c(community, trap, gen.link_varbinds(ifindex, up=up), inform=inform)
    return Datagram(data, ip, 40000, time.time())


async def _events(fac: async_sessionmaker[AsyncSession], kind: str) -> list[dict]:  # type: ignore[type-arg]
    async with fac() as db:
        rows = await db.execute(
            text("SELECT message, payload FROM alert_event WHERE kind = :k ORDER BY time, id"),
            {"k": kind},
        )
        return [{"message": m, **p} for m, p in rows.all()]


async def test_trusted_link_down_makes_an_event_and_an_alert_and_link_up_closes_it(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id = await _node(fac, settings)
    pipe = TrapPipeline(fac, settings)
    await pipe.process([dgram()])
    events = await _events(fac, "trap")
    assert len(events) == 1
    assert "pe-trap" in events[0]["message"]
    assert events[0]["trap_oid"] == gen.STD_TRAPS["linkDown"]
    assert events[0]["source"] == NODE_IP
    assert COMMUNITY not in str(events[0])  # the community is never stored
    assert any(v["value"] == "2" for v in events[0]["varbinds"])
    async with fac() as db:
        alert = (await db.execute(select(Alert).where(Alert.node_id == node_id))).scalar_one()
        assert (alert.source, alert.severity, alert.state) == ("trap", "critical", "active")
        assert "GigabitEthernet0/0/3" in alert.title  # ifIndex 3 mapped to the interface name
    # the same trap again, inside the window: counted, not repeated
    pipe.settings = settings
    await pipe.process([dgram()])
    assert len(await _events(fac, "trap")) == 1
    assert pipe.stats.duplicates == 1
    # linkUp closes the alert
    await pipe.process([dgram(up=True)])
    async with fac() as db:
        alert = (await db.execute(select(Alert).where(Alert.node_id == node_id))).scalar_one()
        assert alert.state == "resolved"
        assert alert.resolved_by == "auto"


async def test_untrusted_traffic_is_recorded_never_acted_on(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id = await _node(fac, settings)
    pipe = TrapPipeline(fac, settings)
    await pipe.process(
        [
            dgram(community="wrong"),  # known node, bad community
            dgram(ip="10.99.99.99"),  # valid community, unknown source
            dgram(community="wrong", ip="10.99.99.98"),  # both bad
            Datagram(b"\x00garbage", "10.99.99.97", 1, time.time()),
            Datagram(gen.build_v1(COMMUNITY), NODE_IP, 1, time.time()),
        ]
    )
    rejected = await _events(fac, "trap_rejected")
    reasons = sorted(e["reason"] for e in rejected)
    assert reasons == [
        "invalid_community",
        "malformed",
        "unknown_source",
        "unknown_source",
        "unsupported_version",
    ]
    assert not await _events(fac, "trap")  # nothing untrusted became a trap event
    async with fac() as db:
        assert (await db.execute(select(Alert).where(Alert.node_id == node_id))).first() is None
    assert all(COMMUNITY not in str(e) and "wrong" not in str(e) for e in rejected)


async def test_untrusted_flood_is_rate_limited_and_the_loss_is_reported(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings)
    small = Settings(trap_rejected_per_source_min=5, trap_rejected_global_min=8)
    pipe = TrapPipeline(fac, small)
    await pipe.process(
        [dgram(ip="10.99.99.1") for _ in range(100)] + [dgram(ip=f"10.98.0.{i}") for i in range(30)]
    )
    rejected = await _events(fac, "trap_rejected")
    assert len(rejected) == 8  # the global cap protects the log
    await pipe.flush()
    summary = [e for e in await _events(fac, "trap_rejected") if e.get("reason") == "rate_limited"]
    assert summary
    assert summary[0]["suppressed"] == 122  # nothing lost silently: the count is recorded


async def test_repeats_become_one_summary_event(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings)
    clock = [1000.0]
    pipe = TrapPipeline(fac, Settings(trap_dedup_s=30), clock=lambda: clock[0])
    await pipe.process([dgram() for _ in range(25)])
    assert len(await _events(fac, "trap")) == 1
    clock[0] += 31
    assert await pipe.flush() == 1
    repeat = await _events(fac, "trap_repeat")
    assert repeat[0]["count"] == 24
    clock[0] += 1
    await pipe.process([dgram()])  # a new window: a new event
    assert len(await _events(fac, "trap")) == 2


async def test_without_a_trap_credential_everything_is_invalid_community(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings, trap_credential=False)
    pipe = TrapPipeline(fac, settings)
    await pipe.process([dgram()])
    assert [e["reason"] for e in await _events(fac, "trap_rejected")] == ["invalid_community"]


OTHER_IP = "127.0.0.2"


async def _profile(db: AsyncSession, settings: Settings, name: str, community: str) -> int:
    cred = await inv.save_credential(
        db,
        SecretBox(settings.secret_key),
        credential=None,
        name=name,
        version=inv.SnmpVersion.V2C,
        community=community,
        use_for_traps=True,
    )
    return cred.id


async def _reasons(fac: async_sessionmaker[AsyncSession]) -> list[tuple[str, str]]:
    return sorted((e["source"], e["reason"]) for e in await _events(fac, "trap_rejected"))


async def test_a_community_only_counts_from_the_node_that_owns_it(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings)  # NODE_IP, profile "tt-trap" with COMMUNITY
    async with fac() as db:
        site = await inv.save_site(db, site=None, name="tt-other")
        await inv.create_node(
            db,
            mgmt_ip=OTHER_IP,
            site_id=site.id,
            role=inv.NodeRole.PE,
            snmp_credential_id=await _profile(db, settings, "tt-trap-other", "zt-other"),
        )
        await db.commit()
    pipe = TrapPipeline(fac, settings)
    await pipe.process([dgram(ip=OTHER_IP), dgram(community="zt-other")])  # swapped
    assert await _reasons(fac) == [
        (NODE_IP, "invalid_community"),
        (OTHER_IP, "invalid_community"),
    ]
    assert not await _events(fac, "trap")
    await pipe.process([dgram(), dgram(community="zt-other", ip=OTHER_IP)])  # each its own
    assert sorted(e["source"] for e in await _events(fac, "trap")) == [NODE_IP, OTHER_IP]


async def test_unmarking_or_reassigning_the_profile_counts_from_the_next_trap(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id = await _node(fac, settings)
    pipe = TrapPipeline(fac, settings)  # the same receiver all along: nothing is reloaded
    await pipe.process([dgram(ifindex=1)])
    assert pipe.stats.trusted == 1

    async def change(sql: str, **params: object) -> None:
        async with fac() as db:
            await db.execute(text(sql), params)
            await db.commit()

    await change("UPDATE snmp_credential SET use_for_traps = false WHERE name = 'tt-trap'")
    await pipe.process([dgram(ifindex=2)])
    assert (pipe.stats.trusted, pipe.stats.rejected) == (1, 1)
    await change("UPDATE snmp_credential SET use_for_traps = true WHERE name = 'tt-trap'")
    await pipe.process([dgram(ifindex=3)])
    assert pipe.stats.trusted == 2
    await change("UPDATE node SET snmp_credential_id = NULL WHERE id = :n", n=node_id)
    async with fac() as db:
        default = await inv.get_default_credential_id(db)
    if default is None:  # no default profile in this database: nothing applies to the node
        await pipe.process([dgram(ifindex=4)])
        assert (pipe.stats.trusted, pipe.stats.rejected) == (2, 2)


@pytest.mark.parametrize("level", ["role", "site", "default"])
async def test_an_inherited_profile_applies_and_the_query_agrees_with_the_resolver(
    fac: async_sessionmaker[AsyncSession], settings: Settings, level: str
) -> None:
    node_id = await _node(fac, settings, trap_credential=False)
    async with fac() as db:
        cred_id = await _profile(db, settings, "tt-inherited", COMMUNITY)
        node = await db.get(Node, node_id)
        assert node
        before_default = await inv.get_default_credential_id(db)
        role_policy = None
        if level == "role":
            role_policy = (
                await db.execute(
                    select(Policy).where(Policy.scope == "role", Policy.role == node.role)
                )
            ).scalar_one_or_none()
            if role_policy:
                pytest.skip("this database already has a policy for the role")
            db.add(Policy(scope="role", role=node.role, settings={"snmp_credential_id": cred_id}))
        elif level == "site":
            site = await db.get(Site, node.site_id)
            assert site
            site.snmp_credential_id = cred_id
        else:
            await inv.set_default_credential(db, cred_id, user_id=None)
        await db.commit()
    try:
        async with fac() as db:
            node = await db.get(Node, node_id)
            assert node
            found = await inv.effective_credential(
                db, node_cred_id=None, site_id=node.site_id, role=node.role
            )
            assert found
            applied = await db.scalar(select(inv.applied_credential_id()).where(Node.id == node_id))
            assert (applied, found[1]) == (found[0].id, level)
            assert applied == cred_id
        pipe = TrapPipeline(fac, settings)
        await pipe.process([dgram()])
        assert pipe.stats.trusted == 1
    finally:
        async with fac() as db:
            await db.execute(
                text("DELETE FROM policy WHERE settings->>'snmp_credential_id' = :c"),
                {"c": str(cred_id)},
            )
            await db.execute(
                text("UPDATE site SET snmp_credential_id = NULL WHERE snmp_credential_id = :c"),
                {"c": cred_id},
            )
            await inv.set_default_credential(db, before_default, user_id=None)
            await db.commit()


async def test_lost_traps_are_told_until_a_later_batch_shows_they_are_over(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _node(fac, settings)
    clock = [time.time()]
    pipe = TrapPipeline(fac, settings, clock=lambda: clock[0])
    real = pipe._one

    async def half(db: AsyncSession, dg: Datagram, *args: object, **kwargs: object) -> None:
        if dg.port == 1:
            raise RuntimeError("cannot store")
        await real(db, dg, *args, **kwargs)  # type: ignore[arg-type]

    def bad(ifindex: int) -> Datagram:
        return replace(dgram(ifindex=ifindex), port=1)

    with monkeypatch.context() as m:
        m.setattr(pipe, "_one", half)
        # each batch stores one trap and loses one: the stored one does not hide the lost
        for i in (1, 3, 5):
            await pipe.process([dgram(ifindex=i), bad(i + 1)])
    assert len(await _events(fac, "trap")) == 3
    assert pipe.failing == 3
    clock[0] += 3600  # silence proves nothing: still told
    assert pipe.failing == 3
    await pipe.process([dgram(ifindex=7)])  # a batch stored whole, long after the losses
    assert pipe.failing == 0
    with monkeypatch.context() as m:
        m.setattr(pipe, "_one", half)
        await pipe.process([bad(8), bad(9), bad(10)])
    await pipe.process([dgram(ifindex=11)])
    assert pipe.failing == 3  # stored again, but the losses are recent
    clock[0] += 301
    assert pipe.failing == 0
    server = Server(fac, settings, port=0)
    assert server.stalled_s == 0
    server.busy, server.busy_since = 1, time.monotonic() - 120
    assert server.stalled_s >= 120
    big = TrapProtocol(server.queue, server.pipeline)
    big.datagram_received(b"x" * 70000, (NODE_IP, 40000))
    stats = server.pipeline.stats
    assert (stats.oversized, stats.queue_dropped) == (1, 0)  # not a full queue


async def test_losses_survive_a_restart_and_a_rejected_batch_does_not_settle_them(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings)
    async with fac() as db:
        await db.execute(text("DELETE FROM system_stat WHERE source = 'trapd'"))
        await db.commit()
    try:
        before = TrapPipeline(fac, settings)
        before._failed(3)
        before.unrecovered = 0  # settled since, but the losses are still recent
        await before.write_stats()  # the last sign of life of the receiver that is about to go
        server = Server(fac, settings, port=0)  # the new process
        await server.start("127.0.0.1")
        try:
            assert server.inherited
            assert server.pipeline.unrecovered == 0  # settled before: stays settled
            assert server.pipeline.failing == 3  # but still recent
            pipe = server.pipeline
            # what any receiver stores, even a broken one: rejections prove nothing
            await pipe.process([dgram(community="wrong"), dgram(ip="10.99.99.99")])
            assert pipe.stats.rejected == 2
            assert pipe.failing == 3
            await pipe.process([dgram(ifindex=5)])  # a good batch does not erase the window
            assert pipe.failing == 3
            later = time.time() + 301
            pipe.clock = lambda: later
            assert pipe.failing == 0  # and it ends by itself, traps or no traps
        finally:
            await server.stop()
    finally:
        async with fac() as db:
            await db.execute(text("DELETE FROM system_stat WHERE source = 'trapd'"))
            await db.commit()


async def test_losses_are_told_at_once_and_no_beat_goes_out_unread(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings)
    async with fac() as db:
        await db.execute(text("DELETE FROM system_stat WHERE source = 'trapd'"))
        await db.commit()

    async def beat() -> dict[str, int]:
        async with fac() as db:
            row = await db.execute(
                text("SELECT data FROM system_stat WHERE source = 'trapd' ORDER BY at DESC LIMIT 1")
            )
            return dict(row.scalar_one())

    server = Server(fac, settings, port=0)
    await server.start("127.0.0.1")
    try:
        for _ in range(100):  # the first sign of life goes out as soon as the receiver is up
            async with fac() as db:
                if (
                    await db.execute(text("SELECT 1 FROM system_stat WHERE source = 'trapd'"))
                ).first():
                    break
            await asyncio.sleep(0.05)
        assert (await beat())["failing"] == 0

        async def broken(*args: object, **kwargs: object) -> None:
            raise RuntimeError("cannot store")

        server.pipeline._one = broken  # type: ignore[method-assign]
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.sendto(dgram().data, ("127.0.0.1", server.bound_port))
        sock.close()
        await server.drain()
        data = await beat()  # without waiting for the next beat (15 s)
        assert (data["failing"], data["unrecovered"]) == (1, 1)
    finally:
        await server.stop()
        async with fac() as db:
            await db.execute(text("DELETE FROM system_stat WHERE source = 'trapd'"))
            await db.commit()

    def down() -> None:
        raise RuntimeError("database down")

    blind = Server(fac, settings, port=0)
    blind.pipeline.factory = down  # type: ignore[assignment]
    assert await blind._inherit_losses() is False
    assert not blind.inherited


async def test_a_late_read_adds_to_what_was_lost_meanwhile(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    now = time.time()
    row = {"unrecovered": 2, "recent": [[now - 20, 2]]}
    pipe = TrapPipeline(fac, settings)
    pipe._failed(4)  # lost while the row could not be read
    pipe.inherit(row)
    assert (pipe.unrecovered, pipe.failing) == (6, 6)
    pipe = TrapPipeline(fac, settings)
    pipe.proved = True  # it has already stored a whole batch
    pipe.inherit(row)
    assert (pipe.unrecovered, pipe.failing) == (0, 2)


@pytest.mark.parametrize(
    "row",
    [
        None,
        "x",
        [1],
        {"unrecovered": "many", "recent": "no"},
        {"unrecovered": float("inf"), "recent": [[1], ["a", 2], [None, None], 7]},
        {"unrecovered": -3, "recent": [[float("inf"), 3], [time.time() + 9999, 3]]},
    ],
)
async def test_a_damaged_row_counts_as_nothing(
    fac: async_sessionmaker[AsyncSession], settings: Settings, row: object
) -> None:
    pipe = TrapPipeline(fac, settings)
    pipe.inherit(row)
    assert pipe.failing == 0


async def test_overlap_with_the_poller_alert_is_not_double_alerted(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id = await _node(fac, settings)
    async with fac() as db:
        comp = (
            await db.execute(select(NodeComponent).where(NodeComponent.node_id == node_id))
        ).scalar_one()
        await db.execute(
            text(
                "INSERT INTO catalog_item (node_id, component_id, category, metric_key, instance, oid, value_type, suggested_interval_s, attrs) VALUES (:n, :c, 'interfaces', 'if.oper_status', 'GigabitEthernet0/0/3', '1.3.6.1.2.1.2.2.1.8.3', 'enum', 300, '{}')"
            ),
            {"n": node_id, "c": comp.id},
        )
        item_id = (
            await db.execute(text("SELECT id FROM catalog_item WHERE node_id = :n"), {"n": node_id})
        ).scalar_one()
        await service.open_alert(
            db,
            dedup_key=f"item:{item_id}:if.oper_status",
            source="rule",
            severity="critical",
            title="Interfaz caída",
            node_id=node_id,
            item_id=item_id,
        )
        await db.commit()
    await TrapPipeline(fac, settings).process([dgram()])
    async with fac() as db:
        alerts = (await db.execute(select(Alert).where(Alert.node_id == node_id))).scalars().all()
        assert [a.source for a in alerts] == ["rule"]  # the trap is an event; no second alert
    assert len(await _events(fac, "trap")) == 1


async def test_real_udp_socket_inform_is_answered_and_garbage_does_not_kill_the_server(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings)
    server = Server(fac, settings, port=0)
    await server.start("127.0.0.1")
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(3)
        sock.sendto(b"not snmp at all", ("127.0.0.1", server.bound_port))
        sock.sendto(dgram(inform=True).data, ("127.0.0.1", server.bound_port))
        loop = asyncio.get_running_loop()
        reply, _ = await loop.run_in_executor(
            None, sock.recvfrom, 4096
        )  # the INFORM is acknowledged
        assert COMMUNITY.encode() in reply
        await server.drain()
        assert len(await _events(fac, "trap")) == 1
        assert [e["reason"] for e in await _events(fac, "trap_rejected")] == ["malformed"]
        sock.close()
    finally:
        await server.stop()


async def test_burst_of_1000_traps_in_10_seconds_loses_less_than_1_percent(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings)
    server = Server(fac, Settings(trap_dedup_s=0), port=0)  # no de-dup: count every trap
    await server.start("127.0.0.1")
    try:
        payloads = [
            gen.build_v2c(COMMUNITY, gen.STD_TRAPS["linkDown"], gen.link_varbinds(1 + i, up=False))
            for i in range(1000)
        ]
        loop = asyncio.get_running_loop()
        started = time.monotonic()
        await loop.run_in_executor(
            None, lambda: gen.send(("127.0.0.1", server.bound_port), payloads, per_second=100)
        )
        elapsed = time.monotonic() - started
        await server.drain(60)
        got = len(await _events(fac, "trap"))
        stats = server.pipeline.stats
        assert elapsed >= 9.0  # it really was spread over ~10 s
        assert got + stats.duplicates >= 990, (got, stats)
        assert stats.queue_dropped == 0
    finally:
        await server.stop()


async def test_unpaced_burst_shows_the_real_margin(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """Worst case: 2000 traps sent back to back (no pacing at all). UDP gives no guarantee; this
    documents the margin of the receiver on this machine and fails below 99 %."""
    await _node(fac, settings)
    server = Server(fac, Settings(trap_dedup_s=0), port=0)
    await server.start("127.0.0.1")
    try:
        payloads = [
            gen.build_v2c(COMMUNITY, gen.STD_TRAPS["linkDown"], gen.link_varbinds(1 + i, up=False))
            for i in range(2000)
        ]
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            None, lambda: gen.send(("127.0.0.1", server.bound_port), payloads)
        )
        await server.drain(60)
        got = len(await _events(fac, "trap"))
        stats = server.pipeline.stats
        print(
            f"UNPACED events={got}/2000 received={stats.received} queue_dropped={stats.queue_dropped}"
        )
        assert got >= 1980
    finally:
        await server.stop()


async def _loop_alerts(fac: async_sessionmaker[AsyncSession]) -> list[Alert]:
    async with fac() as db:
        return list(await db.scalars(select(Alert).where(Alert.rule_key == loop_signals.RULE)))


async def test_loop_udp_mac_storm_and_duplicate(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings)
    server = Server(
        fac,
        settings.model_copy(
            update={"loop_trap_profiles": LOOP_MAP, "trap_ingress_per_source_min": 8}
        ),
        port=0,
    )
    clock = time.time()
    server.pipeline.clock = lambda: clock
    await server.start("127.0.0.1")
    try:
        target = ("127.0.0.1", server.bound_port)
        await asyncio.to_thread(gen.send, target, [packet("mac_flap", COMMUNITY)])
        await asyncio.sleep(0.05)
        await server.drain()
        assert await _loop_alerts(fac) == []
        storm = packet("storm", COMMUNITY)
        await asyncio.to_thread(gen.send, target, [storm, storm, packet("unknown", COMMUNITY)])
        await asyncio.sleep(0.05)
        await server.drain()
        (incident,) = await _loop_alerts(fac)
        assert incident.detail["loop_state"] == "confirmed"
        assert incident.severity == "critical"
        assert incident.detail["count"] == 2
        assert server.pipeline.stats.duplicates == 1
        assert any("loop" not in row for row in await _events(fac, "trap"))
        flood = [packet("storm", COMMUNITY, port=i + 100) for i in range(20)]
        await asyncio.to_thread(gen.send, target, flood)
        await asyncio.sleep(0.05)
        await server.drain()
        assert server.pipeline.stats.ingress_dropped == 16
        assert len(await _loop_alerts(fac)) == 1
    finally:
        await server.stop()


async def test_loop_scope_flood_and_partial_evidence(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    root = await _node(fac, settings)
    async with fac() as db:
        first = await db.get(Node, root)
        assert first
        different = Site(name="tt-different", nemonico="TT-DIF")
        db.add(different)
        await db.flush()
        db.add_all(
            [
                Node(
                    mgmt_ip="127.0.0.2",
                    site_id=first.site_id,
                    role="otro",
                    snmp_credential_id=first.snmp_credential_id,
                ),
                Node(
                    mgmt_ip="127.0.0.3",
                    site_id=different.id,
                    role="otro",
                    snmp_credential_id=first.snmp_credential_id,
                ),
            ]
        )
        await db.commit()
    base = time.time()
    pipe = TrapPipeline(
        fac,
        settings.model_copy(
            update={
                "loop_trap_profiles": LOOP_MAP,
                "trap_ingress_per_source_min": 3,
                "trap_ingress_global_min": 8,
            }
        ),
        clock=lambda: base,
    )

    def event(kind: str, ip: str = NODE_IP, **options) -> Datagram:  # type: ignore[no-untyped-def]
        return Datagram(packet(kind, COMMUNITY, **options), ip, 20162, base)

    await pipe.process([event("stp"), event("stp", "127.0.0.3")])
    assert await _loop_alerts(fac) == []
    await pipe.process([event("stp", "127.0.0.2")])
    (alert,) = await _loop_alerts(fac)
    assert alert.detail["loop_state"] == "suspected"
    assert len({s["node"] for s in alert.detail["signals"]}) == 2
    await pipe.process(
        [event("mac_flap", mac=None), *[event("storm", port=i) for i in range(1, 11)]]
    )
    assert pipe.stats.ingress_dropped == 9
    await pipe.flush()
    seen = await _events(fac, "trap")
    assert any((s.get("loop") or {}).get("state") == "insufficient" for s in seen)
    assert any(
        s.get("reason") == "ingress_rate_limited" for s in await _events(fac, "trap_rejected")
    )
    assert len(await _loop_alerts(fac)) == 1


async def test_loop_lifecycle_late_signal_explicit_silence_and_cooldown(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings)
    clock = [time.time()]
    pipe = TrapPipeline(
        fac, settings.model_copy(update={"loop_trap_profiles": LOOP_MAP}), clock=lambda: clock[0]
    )

    async def send(kind: str, *, late: int = 0) -> None:
        clock[0] += 1
        await pipe.process([Datagram(packet(kind, COMMUNITY), NODE_IP, 20162, clock[0] - late)])

    await send("mac_flap")
    await send("storm")
    (first,) = await _loop_alerts(fac)
    await send("recovery", late=5)
    (current,) = await _loop_alerts(fac)
    assert current.detail["loop_state"] == "confirmed"
    # The delayed duplicate is intentionally drained before accepting a repeated recovery trap.
    clock[0] += 31
    await pipe.flush()
    await send("recovery")
    (current,) = await _loop_alerts(fac)
    assert current.detail["loop_state"] == "recovering"
    assert current.detail["recovery"] == "trap explícito"
    clock[0] += 121
    await pipe.flush()
    (current,) = await _loop_alerts(fac)
    assert current.detail["loop_state"] == "recovered"
    assert current.state == "resolved"

    await send("mac_flap")
    await send("storm")
    (current,) = await _loop_alerts(fac)
    assert current.id == first.id
    assert current.state == "active"
    assert current.detail["loop_state"] == "confirmed"
    clock[0] += 121
    await pipe.flush()
    (current,) = await _loop_alerts(fac)
    assert current.detail["loop_state"] == "recovering"
    assert current.detail["recovery"] == "silencio observado"
    clock[0] += 121
    await pipe.flush()
    (current,) = await _loop_alerts(fac)
    assert current.detail["loop_state"] == "recovered"
    assert current.state == "resolved"
    await send("mac_flap")
    await send("storm")
    clock[0] += 121
    await pipe.flush()
    # A known receiving gap during silence obstructs an automatic recovery claim.
    pipe.stats.queue_dropped += 1
    clock[0] += 121
    await pipe.flush()
    (current,) = await _loop_alerts(fac)
    assert current.detail["loop_state"] == "insufficient"
    assert current.state == "active"


async def test_loop_alternating_link_changes_are_not_duplicates(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings)
    base = time.time()
    pipe = TrapPipeline(fac, settings, clock=lambda: base + 10)
    frames = []
    for i, up in enumerate((False, True, False)):
        e = dgram(up=up)
        frames.append(Datagram(e.data, e.ip, e.port, base + i))
    await pipe.process(frames)
    (current,) = await _loop_alerts(fac)
    assert current.detail["loop_state"] == "suspected"
    assert current.detail["count"] == 3


async def test_loop_web_permissions_audit_and_original_trap(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    from urllib.parse import urlencode

    from tests.integration.webtools import client_for, login, make_user
    from ztnms.core.modules import load_modules
    from ztnms.core.roles import UserRole

    await _node(fac, settings)
    modules = load_modules(["about", "snmp", "discovery", "alerting"])

    def check_empty() -> None:
        with client_for(settings, modules) as client:
            login(client, make_user(settings, UserRole.VIEWER))
            assert "Sin incidentes de loop L2" in client.get("/m/alerting/loops").text
            assert client.get("/api/v1/alerting/loops").json() == {"incidents": [], "signals": []}

    await asyncio.to_thread(check_empty)
    pipe = TrapPipeline(fac, settings.model_copy(update={"loop_trap_profiles": LOOP_MAP}))
    for kind in ("mac_flap", "storm"):
        await pipe.process([Datagram(packet(kind, COMMUNITY), NODE_IP, 20162, time.time())])
    (incident,) = await _loop_alerts(fac)
    base = f"/m/alerting/alert/{incident.id}"

    def check_client() -> None:
        with client_for(settings, modules) as client:
            assert client.get("/api/v1/alerting/loops").status_code in {303, 401}
            token = login(client, make_user(settings, UserRole.VIEWER))
            result = client.get("/api/v1/alerting/loops")
            assert result.status_code == 200
            rows = result.json()
            assert len(rows["incidents"]) == 1
            assert len(rows["signals"]) == 2
            assert COMMUNITY not in result.text
            assert "Loop confirmado" in client.get("/m/alerting/loops").text
            page = client.get(base)
            assert page.status_code == 200
            assert "VLAN" in page.text
            assert "MAC" in page.text
            assert "Evidencia de la regla" in page.text
            assert "Reconocer" not in page.text
            signal = rows["signals"][0]
            raw = client.get(
                "/m/alerting/traps?" + urlencode({"event": signal["id"], "at": signal["at"]})
            )
            assert raw.status_code == 200
            assert signal["oid"] in raw.text
            assert COMMUNITY not in raw.text
            assert client.post(f"{base}/ack", data={"csrf_token": token}).status_code == 403
        with client_for(settings, modules) as client:
            operator = make_user(settings, UserRole.OPERATOR)
            token = login(client, operator)
            assert client.post(f"{base}/ack", data={"csrf_token": token}).status_code == 303
            assert operator in client.get(base).text
            assert client.post(f"{base}/resolve", data={"csrf_token": token}).status_code == 303
            assert "Cerrado por operador" in client.get("/m/alerting/loops").text

    await asyncio.to_thread(check_client)
    async with fac() as db:
        audit = await db.execute(
            text("""
            SELECT action FROM audit_log
            WHERE object_type = 'alert' AND object_id = :id AND action IN ('alert.ack', 'alert.resolve')
        """),
            {"id": str(incident.id)},
        )
        assert sorted(audit.scalars()) == ["alert.ack", "alert.resolve"]


async def test_loop_correlates_saved_lldp_ports_but_separates_unrelated_ports(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    root = await _node(fac, settings)
    async with fac() as db:
        first = await db.get(Node, root)
        assert first
        second = Node(
            mgmt_ip="127.0.0.2",
            site_id=first.site_id,
            role="otro",
            snmp_credential_id=first.snmp_credential_id,
        )
        db.add(second)
        await db.flush()
        db.add(
            NodeComponent(
                node_id=second.id, kind="interface", key="GE0/4", snmp_index="4", attrs={}
            )
        )
        db.add(
            LldpNeighbor(
                node_id=root,
                local_if="GigabitEthernet0/0/3",
                remote_node_id=second.id,
                remote_chassis_id="fixture",
                remote_port_id="4",
                remote_if="GE0/4",
                state="active",
            )
        )
        await db.commit()
    pipe = TrapPipeline(fac, settings.model_copy(update={"loop_trap_profiles": LOOP_MAP}))
    for kind, ip, port in [
        ("guard", NODE_IP, 3),
        ("storm", "127.0.0.2", 4),
        ("guard", NODE_IP, 20),
        ("storm", NODE_IP, 20),
    ]:
        await pipe.process([Datagram(packet(kind, COMMUNITY, port=port), ip, 20162, time.time())])
    incidents = await _loop_alerts(fac)
    assert len(incidents) == 2
    assert {incident.detail["loop_state"] for incident in incidents} == {"confirmed"}
    assert sorted(len({s["node"] for s in row.detail["signals"]}) for row in incidents) == [1, 2]


# --- scoping of the community: the corners the reviews asked to cover (C112-02..04) ---------------


_ROLE_STASH: list[dict[str, object]] = []  # a role policy the database already had


async def _role_policy(db: AsyncSession, node_id: int, value: object) -> None:
    """Set the role policy of the node's role, putting aside the one the database already has."""
    node = await db.get(Node, node_id)
    assert node
    taken = (
        await db.execute(select(Policy).where(Policy.scope == "role", Policy.role == node.role))
    ).scalar_one_or_none()
    if taken:
        _ROLE_STASH.append({"role": taken.role, "settings": dict(taken.settings)})
        await db.delete(taken)
        await db.flush()
    db.add(Policy(scope="role", role=node.role, settings={"snmp_credential_id": value}))


async def _drop_inherited(
    fac: async_sessionmaker[AsyncSession], before_default: int | None
) -> None:
    async with fac() as db:
        await db.execute(text("DELETE FROM policy WHERE scope = 'role' AND role = 'PE'"))
        for kept in _ROLE_STASH:
            db.add(Policy(scope="role", role=kept["role"], settings=kept["settings"]))
        _ROLE_STASH.clear()
        await db.execute(text("UPDATE site SET snmp_credential_id = NULL WHERE name LIKE 'tt-%'"))
        await inv.set_default_credential(db, before_default, user_id=None)
        await db.commit()


@pytest.mark.parametrize(
    ("stored", "applies"),
    [(None, True), ("7", True), ("007", True), (" 7", False), ("7x", False), ("abc", False),
     (True, False), (-1, False), (7.5, False), ("", False)],
)  # fmt: skip
async def test_a_hand_written_profile_id_is_read_the_same_by_the_resolver_and_the_query(
    fac: async_sessionmaker[AsyncSession], settings: Settings, stored: object, applies: bool
) -> None:
    node_id = await _node(fac, settings, trap_credential=False)
    async with fac() as db:
        cred_id = await _profile(db, settings, "tt-text-id", COMMUNITY)
        before_default = await inv.get_default_credential_id(db)
        # the id written as the case asks: "007" stands for the real id with leading zeros
        value = {None: cred_id, "7": str(cred_id), "007": f"00{cred_id}"}.get(stored, stored)  # type: ignore[arg-type]
        await _role_policy(db, node_id, value)
        await inv.set_default_credential(db, None, user_id=None)
        await db.commit()
    try:
        async with fac() as db:
            node = await db.get(Node, node_id)
            assert node
            found = await inv.effective_credential(
                db, node_cred_id=None, site_id=node.site_id, role=node.role
            )
            applied = await db.scalar(select(inv.applied_credential_id()).where(Node.id == node_id))
            assert (found[0].id if found else None) == applied  # the two forms never disagree
            assert (applied == cred_id) is applies
        pipe = TrapPipeline(fac, settings)
        await pipe.process([dgram()])
        assert (pipe.stats.trusted == 1) is applies
    finally:
        await _drop_inherited(fac, before_default)


async def test_precedence_with_the_four_levels_at_once(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """node > role > site > default: while the stronger level is set, only its community counts."""
    node_id = await _node(fac, settings, trap_credential=False)
    async with fac() as db:
        ids = {
            level: await _profile(db, settings, f"tt-{level}", f"zt-{level}")
            for level in ("node", "role", "site", "default")
        }
        before_default = await inv.get_default_credential_id(db)
        node = await db.get(Node, node_id)
        assert node
        site = await db.get(Site, node.site_id)
        assert site
        await _role_policy(db, node_id, ids["role"])
        site.snmp_credential_id = ids["site"]
        await inv.set_default_credential(db, ids["default"], user_id=None)
        node.snmp_credential_id = ids["node"]
        await db.commit()
    pipe = TrapPipeline(fac, settings)
    port = 0
    try:
        for strongest in ("node", "role", "site", "default"):
            for level in ("node", "role", "site", "default"):
                port += 1
                trusted = pipe.stats.trusted
                await pipe.process([dgram(community=f"zt-{level}", ifindex=port)])
                assert (pipe.stats.trusted - trusted == 1) is (level == strongest), (
                    strongest,
                    level,
                )
            async with fac() as db:  # take the strongest level away: the next one takes over
                if strongest == "node":
                    await db.execute(
                        text("UPDATE node SET snmp_credential_id = NULL WHERE id = :n"),
                        {"n": node_id},
                    )
                elif strongest == "role":
                    await db.execute(
                        text("DELETE FROM policy WHERE scope = 'role' AND role = 'PE'")
                    )
                elif strongest == "site":
                    await db.execute(
                        text("UPDATE site SET snmp_credential_id = NULL WHERE name LIKE 'tt-%'")
                    )
                await db.commit()
    finally:
        await _drop_inherited(fac, before_default)


async def test_a_stronger_profile_that_is_not_marked_for_traps_shuts_out_the_weaker_one(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """The profile that applies to the node is the one that counts, even if it is not for traps:
    a marked profile further down the chain must not be used instead."""
    node_id = await _node(fac, settings, trap_credential=False)
    async with fac() as db:
        marked = await _profile(db, settings, "tt-marked", "zt-marked")
        unmarked = await _profile(db, settings, "tt-unmarked", "zt-unmarked")
        await db.execute(
            text("UPDATE snmp_credential SET use_for_traps = false WHERE id = :i"), {"i": unmarked}
        )
        node = await db.get(Node, node_id)
        assert node
        site = await db.get(Site, node.site_id)
        assert site
        site.snmp_credential_id = marked
        node.snmp_credential_id = unmarked
        await db.commit()
    pipe = TrapPipeline(fac, settings)
    await pipe.process(
        [dgram(community="zt-marked", ifindex=1), dgram(community="zt-unmarked", ifindex=2)]
    )
    assert (pipe.stats.trusted, pipe.stats.rejected) == (0, 2)


async def test_a_revocation_inside_one_batch_counts_from_the_next_datagram(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _node(fac, settings)
    pipe = TrapPipeline(fac, settings)
    real = pipe._sender
    calls = 0

    async def revoking(db: AsyncSession, ip: str) -> tuple[int | None, str | None]:
        nonlocal calls
        result = await real(db, ip)
        calls += 1
        if calls == 1:  # the operator unmarks the profile while the batch is being read
            async with fac() as other:
                await other.execute(
                    text("UPDATE snmp_credential SET use_for_traps = false WHERE name = 'tt-trap'")
                )
                await other.commit()
        return result

    pipe._sender = revoking  # type: ignore[method-assign]
    await pipe.process([dgram(ifindex=1), dgram(ifindex=2), dgram(ifindex=3)])
    assert (pipe.stats.trusted, pipe.stats.rejected) == (1, 2)


async def test_the_names_and_sites_of_deleted_nodes_are_dropped(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    gone = await _node(fac, settings)
    async with fac() as db:
        site = await inv.save_site(db, site=None, name="tt-other")
        kept = await inv.create_node(
            db, mgmt_ip=OTHER_IP, site_id=site.id, role=inv.NodeRole.PE,
            snmp_credential_id=await _profile(db, settings, "tt-trap-other", "zt-other"),
        )  # fmt: skip
        await db.commit()
    now = [time.time()]
    pipe = TrapPipeline(fac, settings, clock=lambda: now[0])
    await pipe.process([dgram(), dgram(community="zt-other", ip=OTHER_IP)])
    assert {gone, kept.id} <= set(pipe.labels)
    assert {gone, kept.id} <= set(pipe.sites)
    async with fac() as db:
        await db.execute(text("DELETE FROM node WHERE id = :n"), {"n": gone})
        await db.commit()
    await pipe.process([dgram(community="zt-other", ip=OTHER_IP, ifindex=2)])
    assert gone in pipe.labels  # not yet: it is looked at every few minutes, not every datagram
    now[0] += 700
    await pipe.process([dgram(community="zt-other", ip=OTHER_IP, ifindex=3)])
    assert gone not in pipe.labels
    assert gone not in pipe.sites
    assert kept.id in pipe.labels
    assert kept.id in pipe.sites
