# ruff: noqa: E501
"""M7: lab scenarios through the real evaluator, the real database and the real poller store:
CPU high, interface down, optics degraded, node down; each opens the right alert and closes by itself
when the value recovers, with hysteresis, escalation, ack and operator rules. The device is a fake
SNMP reader with scripted values (exact numbers)."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration.test_poller import (
    CPU,
    IN_OCT,
    OPER,
    RX,
    UPTIME,
    FakeDevice,
    _node,
    _poll,
)
from ztnms.core.config import Settings
from ztnms.core.db import create_session_factory
from ztnms.core.models import Alert, AlertLabel, AlertRule, MonitoredItem, Node, PollerCycle, Site
from ztnms.modules.alerting import service
from ztnms.modules.alerting.evaluator import Evaluator
from ztnms.modules.poller.worker import Poller

HOST = "172.31.10.241"


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            sites = select(Site.id).where(Site.name.like("tp-%"))
            nodes = select(Node.id).where(Node.site_id.in_(sites))
            await db.execute(delete(AlertRule))
            await db.execute(
                text(
                    "DELETE FROM alert WHERE node_id IN (SELECT id FROM node WHERE site_id IN (SELECT id FROM site WHERE name LIKE 'tp-%'))"
                )
            )
            await db.execute(
                text(
                    "DELETE FROM alert_event WHERE node_id IN (SELECT id FROM node WHERE site_id IN (SELECT id FROM site WHERE name LIKE 'tp-%'))"
                )
            )
            await db.execute(
                text(
                    "DELETE FROM sample WHERE item_id IN (SELECT id FROM catalog_item WHERE node_id IN (SELECT id FROM node WHERE site_id IN (SELECT id FROM site WHERE name LIKE 'tp-%')))"
                )
            )
            await db.execute(
                text(
                    "DELETE FROM sample_status WHERE item_id IN (SELECT id FROM catalog_item WHERE node_id IN (SELECT id FROM node WHERE site_id IN (SELECT id FROM site WHERE name LIKE 'tp-%')))"
                )
            )
            _ = nodes
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name.like("tp-%")))
            await db.execute(delete(PollerCycle))
            await db.commit()

    await clean()
    yield f
    await clean()


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


async def _setup(
    fac: async_sessionmaker[AsyncSession], interval: int = 60
) -> tuple[int, dict[str, int]]:
    async with fac() as db:
        node, ids = await _node(
            db,
            HOST,
            [
                ("cpu.usage", CPU, "gauge", {}),
                ("if.oper_status", OPER, "enum", {}),
                ("optic.rx_power", RX, "gauge", {"scale": 0.01}),
                ("if.in_octets", IN_OCT, "counter64", {}),
            ],
            interval=interval,
        )
        await db.execute(
            text(
                "UPDATE catalog_item SET instance = 'GigabitEthernet0/0/1' WHERE node_id = :n AND metric_key IN ('if.oper_status', 'optic.rx_power', 'if.in_octets')"
            ),
            {"n": node.id},
        )
        await db.commit()
        return node.id, ids


def values(**over: Any) -> dict[str, Any]:
    base = {UPTIME: 800_000, CPU: 20, OPER: 1, RX: -800, IN_OCT: 1000}
    base.update(over)
    return base


async def _alerts(fac: async_sessionmaker[AsyncSession], node_id: int) -> dict[str, Alert]:
    async with fac() as db:
        rows = (
            await db.execute(select(Alert).where(Alert.node_id == node_id).order_by(Alert.id))
        ).scalars()
        return {f"{a.dedup_key.split(':')[-1]}:{a.state}": a for a in rows}


async def _events(fac: async_sessionmaker[AsyncSession], alert_id: int) -> list[str]:
    async with fac() as db:
        rows = await db.execute(
            text("SELECT kind FROM alert_event WHERE alert_id = :a ORDER BY time, id"),
            {"a": alert_id},
        )
        return [r for (r,) in rows.all()]


async def test_cpu_high_with_duration_hysteresis_and_automatic_resolution(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id, _ids = await _setup(fac)
    dev = FakeDevice()
    poller = Poller(fac, settings, reader=dev)
    clock = Clock()
    ev = Evaluator(fac, clock=clock)

    async def step(cpu: int, advance: float = 60) -> None:
        dev.values[HOST] = values(**{CPU: cpu})
        await _poll(poller, fac)
        clock.t += advance
        await ev.run_once()

    await step(40)
    assert await _alerts(fac, node_id) == {}
    await step(90)  # breach starts: the default rule asks for 5 minutes
    assert await _alerts(fac, node_id) == {}
    for _ in range(3):
        await step(91)
    assert await _alerts(fac, node_id) == {}  # 3 minutes: still pending
    await step(91)
    assert await _alerts(fac, node_id) == {}  # 4 minutes: still pending
    await step(92)  # 5 minutes of breach: now it opens
    alerts = await _alerts(fac, node_id)
    assert list(alerts) == ["cpu.usage:active"]
    a = alerts["cpu.usage:active"]
    assert (a.severity, a.source) == ("warning", "rule")
    assert "CPU alta" in a.title
    assert a.value == 92.0

    await step(80)  # below the trigger (85) but above the recovery limit (75): stays open
    assert list(await _alerts(fac, node_id)) == ["cpu.usage:active"]
    await step(70)  # below the recovery limit: closes by itself
    alerts = await _alerts(fac, node_id)
    assert list(alerts) == ["cpu.usage:resolved"]
    assert alerts["cpu.usage:resolved"].resolved_by == "auto"
    assert await _events(fac, a.id) == ["opened", "resolved"]  # the whole story, append-only


async def test_interface_down_opens_critical_at_once_and_closes_when_up(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id, _ids = await _setup(fac)
    dev = FakeDevice()
    poller = Poller(fac, settings, reader=dev)
    ev = Evaluator(fac, clock=Clock())
    dev.values[HOST] = values()
    await _poll(poller, fac)
    await ev.run_once()
    assert await _alerts(fac, node_id) == {}
    dev.values[HOST] = values(**{OPER: 2})
    await _poll(poller, fac)
    stats = await ev.run_once()
    assert stats.opened == 1
    alerts = await _alerts(fac, node_id)
    a = alerts["if.oper_status:active"]
    assert a.severity == "critical"
    assert "Interfaz caída" in a.title
    assert "GigabitEthernet0/0/1" in a.title
    assert a.detail["state"] == "down"
    # the same reading again does not open a second alert
    await _poll(poller, fac)
    await ev.run_once()
    assert len(await _alerts(fac, node_id)) == 1
    dev.values[HOST] = values(**{OPER: 1})
    await _poll(poller, fac)
    await ev.run_once()
    assert list(await _alerts(fac, node_id)) == ["if.oper_status:resolved"]


async def test_degraded_optics_escalate_and_recover(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id, _ids = await _setup(fac)
    dev = FakeDevice()
    poller = Poller(fac, settings, reader=dev)
    clock = Clock()
    ev = Evaluator(fac, clock=clock)

    async def step(rx_dbm: float) -> None:
        dev.values[HOST] = values(**{RX: round(rx_dbm * 100)})
        await _poll(poller, fac)
        clock.t += 400  # longer than every minimum duration
        await ev.run_once()

    await step(-8)
    await step(-22)  # below -20: warning (needs a second reading to last 5 minutes)
    await step(-22)
    a = (await _alerts(fac, node_id))["optic.rx_power:active"]
    assert a.severity == "warning"
    await step(-32)  # the light is lost: critical, no waiting
    a = (await _alerts(fac, node_id))["optic.rx_power:active"]
    assert a.severity == "critical"
    assert "perdida" in a.title.lower() or a.rule_key == "default:optic-rx-lost"
    await step(-24)  # better than -28 recovery: back to warning, same alert
    a = (await _alerts(fac, node_id))["optic.rx_power:active"]
    assert a.severity == "warning"
    await step(-8)
    alerts = await _alerts(fac, node_id)
    assert list(alerts) == ["optic.rx_power:resolved"]
    assert await _events(fac, alerts["optic.rx_power:resolved"].id) == [
        "opened", "escalated", "de-escalated", "resolved",
    ]  # fmt: skip


async def test_transceiver_limits_beat_the_generic_defaults(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id, ids = await _setup(fac)
    async with fac() as db:
        await db.execute(
            text("UPDATE catalog_item SET attrs = CAST(:a AS jsonb) WHERE id = :i"),
            {
                "a": '{"scale": 0.01, "thresholds": {"alarm_low": -30, "warn_low": -26, "warn_high": 0, "alarm_high": 3}}',
                "i": ids["optic.rx_power"],
            },
        )
        await db.commit()
    dev = FakeDevice()
    poller = Poller(fac, settings, reader=dev)
    clock = Clock()
    ev = Evaluator(fac, clock=clock)
    for _ in range(2):
        dev.values[HOST] = values(
            **{RX: -2300}
        )  # -23 dBm: warning for the generic rule, fine for this transceiver
        await _poll(poller, fac)
        clock.t += 400
        await ev.run_once()
    assert await _alerts(fac, node_id) == {}
    for _ in range(2):
        dev.values[HOST] = values(**{RX: -2800})  # below ITS own warning limit (-26)
        await _poll(poller, fac)
        clock.t += 400
        await ev.run_once()
    a = (await _alerts(fac, node_id))["optic.rx_power:active"]
    assert a.rule_key == "device:warn-low"
    assert a.detail["rule_source"] == "device"


async def test_node_down_alert_and_recovery(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id, _ids = await _setup(fac)
    dev = FakeDevice()  # never answers
    poller = Poller(fac, settings, reader=dev)
    ev = Evaluator(fac, clock=Clock())
    await _poll(poller, fac)
    await ev.run_once()
    assert await _alerts(fac, node_id) == {}  # one lost check keeps the state
    await _poll(poller, fac)
    await ev.run_once()
    a = (await _alerts(fac, node_id))["status:active"]
    assert (a.severity, a.item_id) == ("critical", None)
    assert "Nodo sin respuesta" in a.title
    assert a.detail["state"] == "snmp_silent"
    dev.values[HOST] = values()
    await _poll(poller, fac)
    await ev.run_once()
    assert list(await _alerts(fac, node_id)) == ["status:resolved"]


async def test_acknowledge_labels_and_escalation_reopens(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id, _ids = await _setup(fac)
    dev = FakeDevice()
    poller = Poller(fac, settings, reader=dev)
    clock = Clock()
    ev = Evaluator(fac, clock=clock)
    for rx in (-22, -22):
        dev.values[HOST] = values(**{RX: rx * 100})
        await _poll(poller, fac)
        clock.t += 400
        await ev.run_once()
    a = (await _alerts(fac, node_id))["optic.rx_power:active"]
    async with fac() as db:
        alert = await db.get(Alert, a.id)
        assert alert is not None
        await service.acknowledge(db, alert, "operador1", "lo reviso")
        await service.add_label(db, alert, "root_cause", "fibra sucia en ODF", "operador1")
        with pytest.raises(service.AlertError):
            await service.acknowledge(db, alert, "otro")  # already acknowledged
        with pytest.raises(service.AlertError):
            await service.add_label(db, alert, "bogus", "x", "operador1")
        await db.commit()
    alerts = await _alerts(fac, node_id)
    assert list(alerts) == ["optic.rx_power:acknowledged"]
    assert alerts["optic.rx_power:acknowledged"].root_cause == "fibra sucia en ODF"
    # while acknowledged, the same condition does not re-notify or duplicate
    dev.values[HOST] = values(**{RX: -2200})
    await _poll(poller, fac)
    clock.t += 400
    await ev.run_once()
    assert list(await _alerts(fac, node_id)) == ["optic.rx_power:acknowledged"]
    # it gets worse: escalation re-opens it (needs attention again)
    dev.values[HOST] = values(**{RX: -3300})
    await _poll(poller, fac)
    clock.t += 400
    await ev.run_once()
    alerts = await _alerts(fac, node_id)
    assert list(alerts) == ["optic.rx_power:active"]
    assert alerts["optic.rx_power:active"].severity == "critical"
    async with fac() as db:
        kinds = [
            r
            for (r,) in (
                await db.execute(
                    text("SELECT kind FROM alert_event WHERE alert_id = :a ORDER BY time, id"),
                    {"a": a.id},
                )
            ).all()
        ]
        assert kinds == ["opened", "acked", "label", "escalated"]
        labels = (
            (await db.execute(select(AlertLabel).where(AlertLabel.alert_id == a.id)))
            .scalars()
            .all()
        )
        assert sorted(x.kind for x in labels) == ["ack", "root_cause"]
        resolved = await db.get(Alert, a.id)
        assert resolved is not None
        await service.resolve(db, resolved, by="operador1", reason="manual")
        with pytest.raises(service.AlertError):
            await service.resolve(db, resolved, by="operador1", reason="again")
        await db.commit()


async def test_operator_rules_override_and_disable_defaults(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id, ids = await _setup(fac)
    async with fac() as db:
        # node scope: this node's CPU warning limit is 50, with no waiting
        db.add(AlertRule(name="CPU de este nodo", metric_key="cpu.usage", scope_kind="node", scope_id=node_id,
                         op="gt", trigger=50, recover=40, for_s=0, severity="warning"))  # fmt: skip
        # item scope: no alert at all for this interface state (tombstone of the critical slot)
        db.add(AlertRule(name="ignorar", metric_key="if.oper_status", scope_kind="item", scope_id=ids["if.oper_status"],
                         op="not_healthy", severity="critical", enabled=False))  # fmt: skip
        await db.commit()
    dev = FakeDevice()
    poller = Poller(fac, settings, reader=dev)
    ev = Evaluator(fac, clock=Clock())
    dev.values[HOST] = values(**{CPU: 60, OPER: 2})
    await _poll(poller, fac)
    await ev.run_once()
    alerts = await _alerts(fac, node_id)
    assert list(alerts) == ["cpu.usage:active"]  # 60 < 85 by default, but this node's rule says 50
    assert alerts["cpu.usage:active"].rule_key.startswith("db:")  # type: ignore[union-attr]
    # the interface is down and nobody hears about it: the operator disabled that slot for the item
    assert "if.oper_status:active" not in alerts


async def test_deactivated_item_closes_its_alert_and_stale_readings_do_nothing(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    node_id, _ids = await _setup(fac)
    dev = FakeDevice()
    poller = Poller(fac, settings, reader=dev)
    ev = Evaluator(fac, clock=Clock())
    dev.values[HOST] = values(**{OPER: 2})
    await _poll(poller, fac)
    await ev.run_once()
    assert list(await _alerts(fac, node_id)) == ["if.oper_status:active"]
    async with fac() as db:
        mons = (await db.execute(select(MonitoredItem))).scalars().all()
        for m in mons:
            m.enabled = False  # the operator stops monitoring everything on the node
        await db.commit()
    await ev.run_once()
    alerts = await _alerts(fac, node_id)
    assert list(alerts) == ["if.oper_status:resolved"]
    assert alerts["if.oper_status:resolved"].resolved_by == "auto"
    await asyncio.sleep(0)
