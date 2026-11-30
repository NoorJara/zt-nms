"""M6: the poller against the real database with a fake SNMP reader (exact values): scheduling by
interval, counters to rates (wrap, reset, reboot), states written only on change, last values,
errors, node state, shards, cycle statistics."""

import asyncio
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_session_factory
from ztnms.core.models import (
    CatalogItem,
    MonitoredItem,
    Node,
    PollerCycle,
    Site,
)
from ztnms.modules.poller import runner
from ztnms.modules.poller.worker import Poller

SITE = "tp-poll"
CPU = "1.3.6.1.4.1.9999.1"
IN_OCT = "1.3.6.1.2.1.31.1.1.1.6.1"
IN32 = "1.3.6.1.2.1.2.2.1.10.1"
OPER = "1.3.6.1.2.1.2.2.1.8.1"
RX = "1.3.6.1.4.1.9999.8.1"
UPTIME = runner.SYS_UPTIME


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            sites = select(Site.id).where(Site.name.like("tp-%"))
            await db.execute(
                text(
                    "DELETE FROM sample WHERE item_id IN (SELECT id FROM catalog_item "
                    "WHERE node_id IN (SELECT id FROM node WHERE site_id IN "
                    "(SELECT id FROM site WHERE name LIKE 'tp-%')))"
                )
            )
            await db.execute(
                text(
                    "DELETE FROM sample_status WHERE item_id IN (SELECT id FROM catalog_item "
                    "WHERE node_id IN (SELECT id FROM node WHERE site_id IN "
                    "(SELECT id FROM site WHERE name LIKE 'tp-%')))"
                )
            )
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name.like("tp-%")))
            await db.execute(delete(PollerCycle))
            await db.commit()

    await clean()
    yield f
    await clean()


async def _node(
    db: AsyncSession, ip: str, items: list[tuple[str, str, str, dict[str, Any]]], interval: int = 60
) -> tuple[Node, dict[str, int]]:
    """items: (metric_key, oid, value_type, attrs). Returns the node and metric -> catalog id."""
    site = (await db.execute(select(Site).where(Site.name == SITE))).scalar_one_or_none()
    if site is None:
        site = await inv.save_site(db, site=None, name=SITE)
    node = await inv.create_node(
        db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.PE, snmp_credential_id=None
    )
    ids: dict[str, int] = {}
    for metric, oid, vtype, attrs in items:
        ci = CatalogItem(
            node_id=node.id, category="x", metric_key=metric, instance=oid, oid=oid,
            value_type=vtype, suggested_interval_s=interval, attrs=attrs,
        )  # fmt: skip
        db.add(ci)
        await db.flush()
        db.add(
            MonitoredItem(catalog_item_id=ci.id, interval_s=interval, enabled=True, origin="auto")
        )
        ids[metric + oid[-2:]] = ci.id
        ids[metric] = ci.id
    await db.flush()
    return node, ids


class FakeDevice:
    """A scripted SNMP agent: set ``values`` between polls."""

    def __init__(self) -> None:
        self.values: dict[str, dict[str, Any]] = {}
        self.calls = 0

    async def __call__(self, job: runner.NodeJob) -> runner.Reading:
        self.calls += 1
        values = self.values.get(job.host)
        if values is None:
            return runner.Reading(False, "tiempo de espera agotado")
        return runner.Reading(True, None, dict(values))


async def _due_now(fac: async_sessionmaker[AsyncSession]) -> None:
    async with fac() as db:
        await db.execute(
            text(
                "UPDATE monitored_item SET poll_slot_at = NULL, "
                "last_polled_at = now() - interval '1 hour'"
            )
        )
        await db.commit()


async def _poll(p: Poller, fac: async_sessionmaker[AsyncSession]) -> int:
    await _due_now(fac)
    started = await p.tick()
    await p.drain()
    return started


async def _samples(fac: async_sessionmaker[AsyncSession], item_id: int) -> list[float]:
    async with fac() as db:
        rows = await db.execute(
            text("SELECT value FROM sample WHERE item_id = :i ORDER BY time"), {"i": item_id}
        )
        return [r for (r,) in rows.all()]


async def test_gauges_counters_states_and_last_values(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node, ids = await _node(
            db,
            "172.31.10.231",
            [
                ("cpu.usage", CPU, "gauge", {}),
                ("optic.rx_power", RX, "gauge", {"scale": 0.01, "invalid": [2147483647]}),
                ("if.in_octets", IN_OCT, "counter64", {}),
                ("if.oper_status", OPER, "enum", {}),
            ],
        )
        await db.commit()
    dev = FakeDevice()
    p = Poller(fac, settings, reader=dev)
    dev.values["172.31.10.231"] = {
        UPTIME: 600_000, CPU: 34, RX: -820, IN_OCT: 1_000_000, OPER: 1,
    }  # fmt: skip
    assert await _poll(p, fac) == 1
    assert await _samples(fac, ids["cpu.usage"]) == [34.0]
    assert await _samples(fac, ids["optic.rx_power"]) == [-8.2]  # scaled by the catalog
    assert await _samples(fac, ids["if.in_octets"]) == []  # first counter sample: baseline only

    dev.values["172.31.10.231"] = {
        UPTIME: 606_000, CPU: 40, RX: 2147483647, IN_OCT: 1_000_000 + 6_000 * 100, OPER: 1,
    }  # fmt: skip
    import asyncio

    await asyncio.sleep(1.1)  # the rate needs elapsed time
    await _poll(p, fac)
    assert await _samples(fac, ids["cpu.usage"]) == [34.0, 40.0]
    assert await _samples(fac, ids["optic.rx_power"]) == [-8.2]  # the "no module" marker is skipped
    rate = (await _samples(fac, ids["if.in_octets"]))[0]
    assert rate > 0

    dev.values["172.31.10.231"][OPER] = 2  # the interface goes down
    await _poll(p, fac)
    await _poll(p, fac)  # a second poll with the same state writes nothing new
    async with fac() as db:
        states = (
            await db.execute(
                text("SELECT value_text FROM sample_status WHERE item_id = :i ORDER BY time"),
                {"i": ids["if.oper_status"]},
            )
        ).all()
        assert [s[0] for s in states] == ["up", "down"]  # written only on change
        rows = (
            await db.execute(
                select(MonitoredItem).join(CatalogItem).where(CatalogItem.node_id == node.id)
            )
        ).scalars()
        by_metric = {
            (await db.get(CatalogItem, m.catalog_item_id)).metric_key: m  # type: ignore[union-attr]
            for m in rows
        }
        assert by_metric["cpu.usage"].last_value == 40.0
        assert by_metric["if.oper_status"].last_text == "down"
        assert by_metric["optic.rx_power"].last_error == "sin dato (valor inválido del equipo)"
        assert by_metric["cpu.usage"].last_polled_at is not None
        refreshed = await db.get(Node, node.id)
        assert refreshed is not None
        assert refreshed.mon_status in ("up", "warning")  # the poller keeps the node state
        assert refreshed.mon_last_ok_at is not None


async def test_counter_wrap_reset_and_reboot_over_polls(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the clock the rates are computed with: the seconds between polls are set here, not waited
    epoch = 1_000_000.0
    clock = SimpleNamespace(time=lambda: epoch, monotonic=time.monotonic)
    monkeypatch.setattr(runner, "time", clock)

    async with fac() as db:
        _node_row, ids = await _node(
            db,
            "172.31.10.232",
            [("if.in_octets", IN32, "counter32", {}), ("if.out_octets", IN_OCT, "counter64", {})],
        )
        await db.commit()
    dev = FakeDevice()
    p = Poller(fac, settings, reader=dev)
    host = "172.31.10.232"
    big = 2**32 - 500
    dev.values[host] = {UPTIME: 1_000_000, IN32: big, IN_OCT: 5_000_000}
    await _poll(p, fac)
    epoch += 8
    dev.values[host] = {UPTIME: 1_000_100, IN32: 1_500, IN_OCT: 5_000_000 + 2_000}  # 32-bit wrap
    await _poll(p, fac)
    # 500 octets up to 2**32 and 1500 after it, over 8 s
    assert await _samples(fac, ids["if.in_octets"]) == [(500 + 1_500) / 8]
    assert await _samples(fac, ids["if.out_octets"]) == [2_000 / 8]

    epoch += 5
    dev.values[host] = {UPTIME: 1_000_200, IN32: 3_000, IN_OCT: 100}  # 64-bit decrease = reset
    await _poll(p, fac)
    assert await _samples(fac, ids["if.in_octets"]) == [250.0, 1_500 / 5]
    assert await _samples(fac, ids["if.out_octets"]) == [250.0]  # nothing for the reset

    epoch += 4
    dev.values[host] = {UPTIME: 50, IN32: 9_999_999, IN_OCT: 900}  # rebooted: uptime went back
    await _poll(p, fac)
    # discarded, baseline restarted
    assert await _samples(fac, ids["if.in_octets"]) == [250.0, 300.0]
    assert await _samples(fac, ids["if.out_octets"]) == [250.0]


async def test_unreachable_node_errors_warning_and_cycle_stats(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node, _ids = await _node(db, "172.31.10.233", [("cpu.usage", CPU, "gauge", {})])
        await db.commit()
    dev = FakeDevice()  # no values: the node does not answer
    p = Poller(fac, settings, reader=dev)
    await _poll(p, fac)
    await _poll(p, fac)
    async with fac() as db:
        item = (await db.execute(select(MonitoredItem))).scalars().first()
        assert item is not None
        assert item.last_error == "tiempo de espera agotado"
        n = await db.get(Node, node.id)
        assert n is not None
        assert (
            n.mon_status == "warning"
        )  # repeated SNMP silence does not prove physical reachability
    await p.flush_stats()
    async with fac() as db:
        cycles = (await db.execute(select(PollerCycle))).scalars().all()
        assert len(cycles) == 1
        c = cycles[0]
        assert (c.nodes, c.errors) == (2, 2)
        assert c.lag_s >= 0
    dev.values["172.31.10.233"] = {UPTIME: 900_000, CPU: 5}  # it comes back
    await _poll(p, fac)
    async with fac() as db:
        n = await db.get(Node, node.id)
        assert n is not None
        assert n.mon_status == "up"


async def test_only_due_items_are_polled_and_disabled_or_gone_are_skipped(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        _n, ids = await _node(
            db,
            "172.31.10.234",
            [("cpu.usage", CPU, "gauge", {}), ("mem.usage", RX, "gauge", {})],
            interval=3600,
        )
        await db.commit()
    dev = FakeDevice()
    dev.values["172.31.10.234"] = {UPTIME: 900_000, CPU: 1, RX: 2}
    p = Poller(fac, settings, reader=dev)
    assert await p.tick() == 1  # never polled: due
    await p.drain()
    assert await p.tick() == 0  # an hour interval: not due again
    async with fac() as db:
        mon = (await db.execute(select(MonitoredItem))).scalars().all()
        mine = [m for m in mon if m.catalog_item_id in ids.values()]
        mine[0].enabled = False
        gone = await db.get(CatalogItem, mine[1].catalog_item_id)
        assert gone is not None
        gone.gone_at = __import__("datetime").datetime.now(__import__("datetime").UTC)
        await db.commit()
    assert await _poll(p, fac) == 0  # one disabled, one gone from the device: nothing to do


async def test_shards_split_the_nodes(fac: async_sessionmaker[AsyncSession]) -> None:
    async with fac() as db:
        a, _ = await _node(db, "172.31.10.235", [("cpu.usage", CPU, "gauge", {})])
        b, _ = await _node(db, "172.31.10.236", [("cpu.usage", CPU, "gauge", {})])
        await db.commit()
    mine = {a.id % 2: a.id, b.id % 2: b.id}
    seen: dict[int, set[int]] = {}
    for idx in (0, 1):
        s = Settings(poller_shard=f"{idx}/2", poller_spread_starts=False)
        async with fac() as db:
            jobs = await runner.plan(db, s)
        seen[idx] = {j.node_id for j in jobs if j.node_id in (a.id, b.id)}
    assert seen[0] | seen[1] == {a.id, b.id}
    assert seen[0] & seen[1] == set()
    if len(mine) == 2:  # the two nodes landed on different shards
        assert all(len(v) == 1 for v in seen.values())


@pytest.mark.parametrize("commit_fails", [False, True])
async def test_job_stats_survive_an_inflight_flush(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    commit_fails: bool,
) -> None:
    poller = Poller(fac, settings)
    item = runner.PollItem(1, 1, CPU, "gauge", "cpu.usage", {})
    job = runner.NodeJob(1, "fixture", None, [item], 1.0, 0)
    poller._record(
        job, runner.JobResult(1, True, None, None, numeric=[(1, 5.0)], duration_ms=20, lag_s=3)
    )
    flushing, recorded = asyncio.Event(), asyncio.Event()
    real_commit = AsyncSession.commit

    async def delayed_commit(session: AsyncSession) -> None:
        flushing.set()
        await asyncio.wait_for(recorded.wait(), timeout=5)
        if commit_fails:
            raise RuntimeError("simulated rollback before commit")
        await real_commit(session)

    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "commit", delayed_commit)
        async with asyncio.TaskGroup() as tasks:

            async def flush() -> None:
                if commit_fails:
                    with pytest.raises(RuntimeError, match="simulated rollback"):
                        await poller.flush_stats()
                else:
                    await poller.flush_stats()

            tasks.create_task(flush())
            await asyncio.wait_for(flushing.wait(), timeout=5)
            poller._record(
                job, runner.JobResult(1, False, None, None, errors=1, duration_ms=80, lag_s=7)
            )
            recorded.set()

    await poller.flush_stats()
    async with fac() as db:
        cycles = await db.scalars(select(PollerCycle).order_by(PollerCycle.id))
        observed = [(c.nodes, c.items, c.samples, c.errors, c.duration_ms, c.lag_s) for c in cycles]
    if commit_fails:
        assert observed == [(2, 2, 1, 1, 50, 7)]
    else:
        assert observed == [(1, 1, 1, 0, 20, 3), (1, 1, 0, 1, 80, 7)]


async def test_window_defers_optional_metrics_without_disabling_base(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    from datetime import UTC, datetime

    from ztnms.core import policy as pol

    async with fac() as db:
        node, ids = await _node(
            db,
            "198.18.250.1",
            [
                ("cpu.usage", CPU, "gauge", {}),
                ("if.oper", OPER, "gauge", {}),
            ],
        )
        base = await db.get(CatalogItem, ids["cpu.usage"])
        assert base is not None
        base.category = "base"
        await pol.save_policy(
            db,
            pol.Scope.NODE,
            {"poll_window": "5 22:00-06:00 America/Santiago"},
            node_id=node.id,
            user_id=None,
        )
        await db.commit()
    async with fac() as db:
        closed = datetime(2026, 1, 24, 0, tzinfo=UTC)
        opened = datetime(2026, 1, 24, 2, tzinfo=UTC)
        jobs = await runner.plan(db, settings, now=closed)
        assert [item.oid for job in jobs if job.node_id == node.id for item in job.items] == [CPU]
        jobs = await runner.plan(db, settings, now=opened)
        assert {item.oid for job in jobs if job.node_id == node.id for item in job.items} == {
            CPU,
            OPER,
        }
        await pol.save_policy(
            db, pol.Scope.NODE, {"poll_window": "siempre"}, node_id=node.id, user_id=None
        )
        jobs = await runner.plan(db, settings, now=closed)
        assert {item.oid for job in jobs if job.node_id == node.id for item in job.items} == {
            CPU,
            OPER,
        }


async def test_deadline_survives_late_read_and_restart_without_catchup(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    anchor = datetime(2026, 1, 1, tzinfo=UTC)
    now = anchor

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return now if tz else now.replace(tzinfo=None)

    monkeypatch.setattr(runner, "datetime", Clock)
    async with fac() as db:
        _, ids = await _node(db, "172.31.10.242", [("cpu.usage", CPU, "gauge", {})], interval=60)
        await db.execute(
            text("UPDATE monitored_item SET last_polled_at = :at WHERE catalog_item_id = :id"),
            {"at": anchor, "id": ids["cpu.usage"]},
        )
        await db.commit()

    async def late_reader(_job: runner.NodeJob) -> runner.Reading:
        nonlocal now
        now += timedelta(seconds=20)
        return runner.Reading(True, values={CPU: 4})

    now = anchor + timedelta(seconds=60)
    poller = Poller(fac, settings, reader=late_reader)
    assert await poller.tick() == 1
    await poller.drain()
    async with fac() as db:
        mon = await db.scalar(
            select(MonitoredItem).where(MonitoredItem.catalog_item_id == ids["cpu.usage"])
        )
        assert mon is not None
        assert mon.last_polled_at == anchor + timedelta(seconds=80)
        assert mon.poll_slot_at == anchor + timedelta(seconds=60)
        assert not await runner.plan(db, settings, now=anchor + timedelta(seconds=119))
        jobs = await runner.plan(db, settings, now=anchor + timedelta(seconds=120))
        assert len(jobs) == 1
        assert jobs[0].items[0].due_at == anchor + timedelta(seconds=120)

    # Restart a worker after three more deadlines have elapsed.
    now = anchor + timedelta(seconds=301)
    restarted = Poller(fac, settings, reader=late_reader)
    assert await restarted.tick() == 1
    await restarted.drain()
    assert await restarted.tick() == 0
    async with fac() as db:
        assert not await runner.plan(db, settings, now=anchor + timedelta(seconds=359))
        jobs = await runner.plan(db, settings, now=anchor + timedelta(seconds=360))
        assert len(jobs) == 1
        assert jobs[0].items[0].due_at == anchor + timedelta(seconds=360)


def test_phase_spread_is_stable_and_covers_the_interval() -> None:
    hosts = [f"172.31.29.{i}" for i in range(30, 80)]
    phases = {host: runner.phase_offset(host, "snmp", 60) for host in hosts}
    assert phases == {host: runner.phase_offset(host, "snmp", 60) for host in reversed(hosts)}
    assert min(phases.values()) < 10
    assert max(phases.values()) > 48
    assert len(set(phases.values())) > 25


async def test_restart_keeps_phase_and_waits_for_each_hosts_release(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    settings = settings.model_copy(update={"poller_spread_starts": True})
    nominal = datetime(2026, 1, 1, tzinfo=UTC)
    host = "172.31.10.243"
    offset = runner.phase_offset(host, "snmp", 60)
    assert offset > 0
    async with fac() as db:
        await _node(db, host, [("cpu.usage", CPU, "gauge", {})], interval=60)
        await db.execute(text("UPDATE monitored_item SET poll_slot_at = :slot"), {"slot": nominal})
        await db.commit()
        for round_no in (1, 7):
            due = nominal + timedelta(minutes=round_no)
            eligible = due + timedelta(seconds=offset)
            assert not await runner.plan(db, settings, now=eligible - timedelta(milliseconds=1))
            jobs = await runner.plan(db, settings, now=eligible)
            assert len(jobs) == 1
            assert jobs[0].host == host
            assert jobs[0].items[0].offset_s == offset
            slot, skipped = runner.advance_slot(
                jobs[0].items[0].due_at or nominal, eligible - timedelta(seconds=offset), 60
            )
            assert slot == due
            assert skipped == round_no - 1


async def test_four_shards_keep_unique_ownership_after_restart(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    anchor = datetime(2026, 1, 1, tzinfo=UTC)
    now = anchor

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return now if tz else now.replace(tzinfo=None)

    monkeypatch.setattr(runner, "datetime", Clock)
    ownership, item_ids = {}, []
    async with fac() as db:
        for suffix in range(10, 18):
            host = f"198.18.0.{suffix}"
            node, ids = await _node(db, host, [("cpu.usage", CPU, "gauge", {})])
            ownership[host] = node.id % 4
            item_ids.append(ids["cpu.usage"])
        await db.execute(
            text(
                "UPDATE monitored_item SET poll_slot_at = :slot WHERE catalog_item_id = ANY(:ids)"
            ),
            {"slot": anchor - timedelta(seconds=60), "ids": item_ids},
        )
        await db.commit()

    reads = []

    def worker(index: int) -> Poller:
        async def reader(job: runner.NodeJob) -> runner.Reading:
            reads.append((index, job.host, now))
            return runner.Reading(True, values={CPU: 4})

        config = settings.model_copy(
            update={"poller_shard": f"{index}/4", "poller_spread_starts": False}
        )
        return Poller(fac, config, reader=reader)

    async def poll_all(workers: list[Poller]) -> int:
        admitted = await asyncio.gather(*(poller.tick() for poller in workers))
        await asyncio.gather(*(poller.drain() for poller in workers))
        return sum(admitted)

    assert await poll_all([worker(i) for i in range(4)]) == 8
    restarted = [worker(i) for i in range(4)]
    assert await poll_all(restarted) == 0
    now += timedelta(seconds=60)
    assert await poll_all(restarted) == 8
    assert await poll_all(restarted) == 0

    expected = {
        (owner, host, instant) for host, owner in ownership.items() for instant in (anchor, now)
    }
    assert len(reads) == len(expected)
    assert set(reads) == expected
    for item in item_ids:
        assert len(await _samples(fac, item)) == 2
