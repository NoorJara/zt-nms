# ruff: noqa: F811, E501
"""Backoff of silent targets through the real poller and database (M16, ADR-080).
Synthetic node 198.18.251.x; nothing leaves the host."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.test_poller import CPU, _node, fac  # noqa: F401
from ztnms.core.config import Settings
from ztnms.core.models import CatalogItem, Event, MonitoredItem, Node
from ztnms.modules.poller import runner
from ztnms.modules.poller.backoff import Availability, Backoff, gap_cycles
from ztnms.modules.poller.worker import Poller
from ztnms.modules.snmp.client import ErrorKind

IP = "198.18.251.1"
T0 = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)


class Script:
    """The agent's next answer, set by the test; it also records each job's result."""

    def __init__(self) -> None:
        self.mode = "silent"
        self.results: list[runner.JobResult] = []

    async def __call__(self, job: runner.NodeJob) -> runner.Reading:
        if self.mode == "silent":
            return runner.Reading(False, "tiempo de espera agotado", failure_kind=ErrorKind.TIMEOUT)
        if self.mode == "credential":
            return runner.Reading(False, "acceso rechazado", failure_kind=ErrorKind.AUTH_FAILURE)
        values: dict[str, Any] = {runner.SYS_UPTIME: 9_000_000}
        if self.mode == "degraded":  # alive, but one request of the read failed
            return runner.Reading(
                True, None, values, item_errors={i.oid: "sin dato" for i in job.items}
            )
        values.update({i.oid: 5 for i in job.items})
        return runner.Reading(True, None, values)


async def _cycle(
    p: Poller, fac: async_sessionmaker[AsyncSession], script: Script
) -> runner.JobResult:
    """Make the item due on a nominal grid (T0) and run exactly one read."""
    async with fac() as db:
        await db.execute(
            text("UPDATE monitored_item SET poll_slot_at = :t, last_polled_at = :t"), {"t": T0}
        )
        await db.commit()
    seen: list[runner.JobResult] = []
    original = p._record
    p._record = lambda job, res: (seen.append(res), original(job, res))[1]  # type: ignore[method-assign]
    assert await p.tick() == 1
    await p.drain()
    p._record = original  # type: ignore[method-assign]
    return seen[0]


async def _setup(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> tuple[Poller, Script, int]:
    async with fac() as db:
        node, _ids = await _node(db, IP, [("cpu.usage", CPU, "gauge", {})])
        node.mon_status = "up"
        await db.commit()
        node_id = node.id
    script = Script()
    poller = Poller(
        fac,
        settings.model_copy(update={"poller_backoff_after": 3, "poller_backoff_max_cycles": 8}),
        reader=script,
    )
    return poller, script, node_id


async def _state(fac: async_sessionmaker[AsyncSession], node_id: int) -> tuple[Node, MonitoredItem]:
    async with fac() as db:
        node = (await db.execute(select(Node).where(Node.id == node_id))).scalar_one()
        item = (
            await db.execute(
                select(MonitoredItem)
                .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                .where(CatalogItem.node_id == node_id)
            )
        ).scalar_one()
        return node, item


async def test_silence_goes_transient_then_unreachable_then_backs_off_on_the_grid(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    p, script, node_id = await _setup(fac, settings)
    seen = []
    for _ in range(6):
        seen.append(await _cycle(p, fac, script))
    states = [r.availability for r in seen]
    gaps = [r.backoff_gap for r in seen]
    assert states[:2] == ["transient_timeout"] * 2
    assert states[2:] == ["unreachable_by_check"] * 4
    assert gaps[:2] == [1, 1]  # never on an isolated timeout
    expected = [gap_cycles(IP, Availability.UNREACHABLE, n, Backoff(3, 8)) for n in (3, 4, 5, 6)]
    assert gaps[2:] == expected  # 2, 4(+host extra cycle), 8, capped at 8
    assert expected[0] == 2
    assert expected[-1] == 8
    assert expected == sorted(expected)
    node, item = await _state(fac, node_id)
    assert node.mon_status != "down"  # this machine never declares a node down
    assert node.mon_status == "warning"
    # the pushed deadline is still on the nominal grid anchored at T0
    assert item.poll_slot_at is not None
    assert (item.poll_slot_at - T0).total_seconds() % 60 == 0
    assert item.poll_slot_at >= datetime.now(UTC) + timedelta(seconds=60 * (gaps[5] - 1) - 60)
    async with fac() as db:
        events = (
            (
                await db.execute(
                    select(Event).where(Event.kind == "poller_backoff", Event.node_id == node_id)
                )
            )
            .scalars()
            .all()
        )
    assert len(events) == 1  # one event on entering, not one per read


async def test_a_credential_error_never_backs_off(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    p, script, _ = await _setup(fac, settings)
    script.mode = "credential"
    results = [await _cycle(p, fac, script) for _ in range(6)]
    assert {r.availability for r in results} == {"credential"}
    assert {r.backoff_gap for r in results} == {1}


async def test_a_degraded_but_alive_node_is_reachable_at_normal_cadence(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    p, script, _ = await _setup(fac, settings)
    script.mode = "degraded"
    results = [await _cycle(p, fac, script) for _ in range(4)]
    assert {r.availability for r in results} == {"reachable"}
    assert {r.backoff_gap for r in results} == {1}


async def test_recovery_returns_to_the_normal_cadence_and_is_recorded(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    p, script, node_id = await _setup(fac, settings)
    for _ in range(5):
        await _cycle(p, fac, script)
    script.mode = "up"
    back = await _cycle(p, fac, script)
    assert back.availability == "reachable"
    assert back.backoff_gap == 1
    node, _item = await _state(fac, node_id)
    assert node.mon_fail_count == 0
    async with fac() as db:
        messages = [
            m
            for (m,) in (
                await db.execute(
                    select(Event.message).where(
                        Event.kind == "poller_backoff", Event.node_id == node_id
                    )
                )
            ).all()
        ]
    assert any("vuelve a responder" in m for m in messages)


async def test_a_fresh_sign_of_life_elsewhere_keeps_the_cadence(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    p, script, node_id = await _setup(fac, settings)
    async with fac() as db:
        await db.execute(
            text(
                "INSERT INTO alert_event (time, node_id, kind, severity, message) VALUES (now(), :n, 'trap', 'info', 'tw_backoff trap')"
            ),
            {"n": node_id},
        )
        await db.commit()
    results = [await _cycle(p, fac, script) for _ in range(5)]
    try:
        assert [r.availability for r in results][2:] == ["alive_other_protocol"] * 3
        assert {r.backoff_gap for r in results} == {1}
    finally:
        async with fac() as db:
            await db.execute(text("DELETE FROM alert_event WHERE message = 'tw_backoff trap'"))
            await db.commit()


async def test_a_recent_cli_read_counts_as_a_sign_of_life(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    _p, _script, node_id = await _setup(fac, settings)
    async with fac() as db:
        cat = CatalogItem(
            node_id=node_id, category="x", metric_key="cli.x", instance="x", oid="cli",
            value_type="gauge", suggested_interval_s=300, attrs={"source": "cli"},
        )  # fmt: skip
        db.add(cat)
        await db.flush()
        db.add(
            MonitoredItem(
                catalog_item_id=cat.id,
                interval_s=300,
                enabled=True,
                origin="auto",
                last_at=datetime.now(UTC),
            )
        )
        await db.commit()
        assert await runner.alive_elsewhere(db, node_id, datetime.now(UTC))
        await db.execute(
            text(
                "UPDATE monitored_item SET last_error = 'x' WHERE last_at IS NOT NULL AND catalog_item_id = :c"
            ),
            {"c": cat.id},
        )
        await db.commit()
        assert not await runner.alive_elsewhere(db, node_id, datetime.now(UTC))
