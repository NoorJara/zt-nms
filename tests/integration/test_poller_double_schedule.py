# ruff: noqa: F811, E501
"""Audit #6: with ``poller_per_node`` > 1 a second tick must not plan again the items whose job is
still in flight. A simulated reader holds the first SNMP job until it is told to go; a second
``tick()`` runs meanwhile. Synthetic node 198.18.250.x."""

import asyncio
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.test_poller import CPU, UPTIME, _node, fac  # noqa: F401
from ztnms.core.config import Settings
from ztnms.core.models import MonitoredItem
from ztnms.modules.poller import runner
from ztnms.modules.poller.worker import Poller

IP = "198.18.250.1"
OTHER = "1.3.6.1.4.1.9999.2"


class HoldingReader:
    """A device that does not answer until ``release`` is set; records what each job asked for."""

    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.jobs: list[list[int]] = []  # the catalog item ids of every job it was given
        self.monitored: list[list[int]] = []  # and their monitored_item ids

    async def __call__(self, job: runner.NodeJob) -> runner.Reading:
        self.jobs.append(sorted(i.item_id for i in job.items))
        self.monitored.append(sorted(i.monitored_id for i in job.items))
        await self.release.wait()
        values: dict[str, Any] = {UPTIME: 1000}
        values.update({i.oid: 5 for i in job.items})
        return runner.Reading(True, None, values)


async def _wait_for(cond: Any, seconds: float = 5.0) -> None:
    for _ in range(int(seconds / 0.02)):
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("the condition never held")


async def _scenario(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> tuple[list[list[int]], dict[str, int]]:
    async with fac() as db:
        _n, ids = await _node(
            db, IP, [("cpu.usage", CPU, "gauge", {}), ("mem.usage", OTHER, "gauge", {})]
        )
        await db.commit()
    reader = HoldingReader()
    two = settings.model_copy(update={"poller_per_node": 2})
    poller = Poller(fac, two, reader=reader)
    first = await poller.tick()
    await _wait_for(lambda: len(reader.jobs) == 1)  # the first job is in flight, holding
    second = await poller.tick()  # the same items are still pending: nothing new is due
    await asyncio.sleep(0.2)  # let a second job start if the tick planned one
    started = {"first": first, "second": second}
    reader.release.set()
    await poller.drain()
    async with fac() as db:
        started["samples"] = int(
            (
                await db.execute(
                    text("SELECT count(*) FROM monitored_item WHERE last_polled_at IS NOT NULL")
                )
            ).scalar_one()
        )
    assert set(ids.values())  # the catalog ids the jobs refer to
    return reader, started


async def test_a_second_tick_does_not_plan_the_items_that_are_still_in_flight(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    reader, started = await _scenario(fac, settings)
    jobs = reader.jobs
    flat = [i for job in jobs for i in job]
    repeated = sorted({i for i in flat if flat.count(i) > 1})
    print(
        f"\njobs given to the reader (catalog item ids): {jobs}; monitored ids: {reader.monitored}; "
        f"first tick started {started['first']}, second {started['second']}; repeated: {repeated}"
    )
    assert started["first"] == 1
    assert repeated == [], f"the same items were planned twice: {repeated}"
    assert started["second"] == 0
    assert len(jobs) == 1


async def test_reference_a_single_slot_per_node_never_repeats(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """The control: with the default one slot per node the second tick skips the busy node."""
    async with fac() as db:
        await _node(db, IP, [("cpu.usage", CPU, "gauge", {}), ("mem.usage", OTHER, "gauge", {})])
        await db.commit()
    reader = HoldingReader()
    poller = Poller(fac, settings.model_copy(update={"poller_per_node": 1}), reader=reader)
    assert await poller.tick() == 1
    await _wait_for(lambda: len(reader.jobs) == 1)
    assert await poller.tick() == 0
    reader.release.set()
    await poller.drain()
    assert len(reader.jobs) == 1
    async with fac() as db:
        assert (await db.execute(select(MonitoredItem.id))).first() is not None


class FailingFirst:
    """The first job it is given dies (a device that breaks the read); the later ones answer."""

    def __init__(self) -> None:
        self.jobs: list[list[int]] = []

    async def __call__(self, job: runner.NodeJob) -> runner.Reading:
        self.jobs.append(sorted(i.item_id for i in job.items))
        if len(self.jobs) == 1:
            raise RuntimeError("the read broke")
        return runner.Reading(True, None, {UPTIME: 1000, **{i.oid: 5 for i in job.items}})


async def test_a_second_job_only_for_other_due_items_and_never_for_those_in_flight(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node, ids = await _node(db, IP, [("cpu.usage", CPU, "gauge", {})])
        await db.commit()
    reader = HoldingReader()
    poller = Poller(fac, settings.model_copy(update={"poller_per_node": 2}), reader=reader)
    assert await poller.tick() == 1
    await _wait_for(lambda: len(reader.jobs) == 1)
    assert await poller.tick() == 0  # the same item is still in flight: nothing else is due
    # a NEW item becomes due on that node while the first job is still running
    async with fac() as db:
        from ztnms.core.models import CatalogItem

        ci = CatalogItem(
            node_id=node.id,
            category="x",
            metric_key="mem.usage",
            instance=OTHER,
            oid=OTHER,
            value_type="gauge",
            suggested_interval_s=60,
            attrs={},
        )
        db.add(ci)
        await db.flush()
        db.add(MonitoredItem(catalog_item_id=ci.id, interval_s=60, enabled=True, origin="auto"))
        await db.commit()
        new_id = ci.id
    assert await poller.tick() == 1  # a second job, with the second SNMP slot...
    await _wait_for(lambda: len(reader.jobs) == 2)
    assert reader.jobs[1] == [new_id]  # ...for the OTHER item only
    assert ids["cpu.usage"] not in reader.jobs[1]
    assert await poller.tick() == 0  # both slots are used and both items are reserved
    reader.release.set()
    await poller.drain()
    assert poller.reserved == set()  # released when the jobs ended


async def test_a_failed_read_releases_its_items_so_they_can_be_planned_again(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        await _node(db, IP, [("cpu.usage", CPU, "gauge", {}), ("mem.usage", OTHER, "gauge", {})])
        await db.commit()
    reader = FailingFirst()
    poller = Poller(fac, settings.model_copy(update={"poller_per_node": 2}), reader=reader)
    assert await poller.tick() == 1
    await poller.drain()  # the first job raised: its reservation must be gone
    assert poller.reserved == set()
    assert (
        await poller.tick() == 1
    )  # the same items are planned again (nothing was stored for them)
    await poller.drain()
    assert reader.jobs[0] == reader.jobs[1]  # the same items, the second time they were read
    assert len(reader.jobs) == 2


async def test_a_cancelled_read_releases_its_items(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        await _node(db, IP, [("cpu.usage", CPU, "gauge", {})])
        await db.commit()
    reader = HoldingReader()
    poller = Poller(fac, settings.model_copy(update={"poller_per_node": 2}), reader=reader)
    assert await poller.tick() == 1
    await _wait_for(lambda: len(reader.jobs) == 1)
    assert len(poller.reserved) == 1
    for task in list(poller.tasks):
        task.cancel()  # the read is cancelled while the device is silent (shutdown, timeout)
    await asyncio.gather(*poller.tasks, return_exceptions=True)
    await asyncio.sleep(0)
    assert poller.reserved == set()
    assert poller.running == {}  # and the node's slot too
    reader.release.set()
    assert await poller.tick() == 1  # the item can be planned again
    await poller.drain()


@pytest.mark.parametrize("finish", ["success", "failure", "timeout", "cancel"])
async def test_a_released_slot_starts_the_next_waiter_without_another_tick(
    fac: async_sessionmaker[AsyncSession], settings: Settings, finish: str
) -> None:
    hosts = [f"198.18.250.{i}" for i in range(1, 5)]
    async with fac() as db:
        for host in hosts:
            await _node(db, host, [("cpu.usage", CPU, "gauge", {})])
        await db.commit()

    release = asyncio.Event()
    keep_busy = asyncio.Event()
    entries: dict[str, asyncio.Task[Any]] = {}
    active = peak = 0

    async def reader(job: runner.NodeJob) -> runner.Reading:
        nonlocal active, peak
        task = asyncio.current_task()
        assert task is not None
        entries[job.host] = task
        active += 1
        peak = max(peak, active)
        try:
            if job.host == hosts[0]:
                await release.wait()
                if finish == "failure":
                    raise RuntimeError("fixture transport error")
                if finish == "timeout":
                    return runner.Reading(False, "fixture timeout")
            elif job.host == hosts[1]:
                await keep_busy.wait()
            return runner.Reading(True, None, {UPTIME: 1000, CPU: 5})
        finally:
            active -= 1

    poller = Poller(fac, settings.model_copy(update={"poller_max_inflight": 2}), reader)
    try:
        assert await poller.tick() == 4
        await _wait_for(lambda: len(entries) == 2)
        assert set(entries) == set(hosts[:2])
        if finish == "cancel":
            entries[hosts[0]].cancel()
        else:
            release.set()
        await _wait_for(lambda: len(entries) == 4)
        assert not entries[hosts[1]].done()
        assert peak == 2
    finally:
        release.set()
        keep_busy.set()
        await asyncio.wait_for(poller.drain(), timeout=5)
    assert poller.reserved == set()


async def test_cancel_before_the_coroutine_starts_releases_reservation(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        await _node(db, IP, [("cpu.usage", CPU, "gauge", {})])
        await db.commit()
    reader = HoldingReader()
    poller = Poller(fac, settings, reader)
    assert await poller.tick() == 1
    task = next(iter(poller.tasks))
    assert not reader.jobs
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert poller.reserved == set()
    assert poller.running == {}
    reader.release.set()
    assert await poller.tick() == 1
    await poller.drain()


async def test_overlapping_ticks_admit_one_job_per_item(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        await _node(db, IP, [("cpu.usage", CPU, "gauge", {})])
        await db.commit()
    reader = HoldingReader()
    poller = Poller(fac, settings, reader)
    try:
        counts = await asyncio.gather(poller.tick(), poller.tick())
        assert sorted(counts) == [0, 1]
    finally:
        reader.release.set()
        await asyncio.wait_for(poller.drain(), timeout=5)
    assert len(reader.jobs) == 1


async def test_overdue_burst_is_bounded_and_oldest_enters_first(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        for i in range(1, 25):
            await _node(db, f"198.18.250.{i}", [("cpu.usage", CPU, "gauge", {})])
        await db.execute(
            text(
                "UPDATE monitored_item SET poll_slot_at = NULL, last_polled_at = now() - interval '1 hour' "
                "WHERE catalog_item_id IN (SELECT c.id FROM catalog_item c JOIN node n ON n.id=c.node_id "
                "WHERE n.mgmt_ip=inet '198.18.250.24')"
            )
        )
        await db.commit()
    reader = HoldingReader()
    poller = Poller(fac, settings.model_copy(update={"poller_max_inflight": 2}), reader)
    try:
        first = await poller.tick()
        assert first == 4, f"admitted {first} tasks for two slots"
        await _wait_for(lambda: len(reader.jobs) == 2)
        assert len(poller.tasks) == 4
        async with fac() as db:
            oldest = await db.scalar(
                text(
                    "SELECT c.id FROM catalog_item c JOIN node n ON n.id=c.node_id "
                    "WHERE n.mgmt_ip=inet '198.18.250.24'"
                )
            )
        assert reader.jobs[0] == [oldest]
    finally:
        reader.release.set()
        await poller.drain()
