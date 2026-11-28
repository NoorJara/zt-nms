"""Opening, re-evaluation and recovery of alarms, through the real poller store, the real
evaluator and the real trap pipeline: what closes an alarm is a reading that proves the recovery,
never silence, an error or the hysteresis of a rule that did not open it."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.test_alert_scenarios import (
    HOST,
    Clock,
    _alerts,
    _events,
    _setup,
    fac,  # noqa: F401 - fixture
    values,
)
from tests.integration.test_poller import OPER, RX, FakeDevice, _poll
from ztnms.core.config import Settings
from ztnms.core.models import Alert, AlertRule, MonitoredItem, Node, NodeComponent
from ztnms.modules.alerting import condition
from ztnms.modules.alerting.evaluator import Evaluator
from ztnms.modules.alerting.trapd import TrapPipeline
from ztnms.modules.poller import runner
from ztnms.modules.poller.worker import Poller
from ztnms.modules.snmp.client import ErrorKind

Factory = async_sessionmaker[AsyncSession]


class Refusing(FakeDevice):
    """A device whose reads fail the way ``kind`` says (None: it answers)."""

    kind: ErrorKind | None = None

    async def __call__(self, job: runner.NodeJob) -> runner.Reading:
        if self.kind is None:
            return await super().__call__(job)
        return runner.Reading(False, "fallo", failure_kind=self.kind)


class Run:
    def __init__(
        self,
        fac: Factory,  # noqa: F811
        settings: Settings,
        device: FakeDevice | None = None,
    ):
        self.fac = fac
        self.device = device or FakeDevice()
        self.poller = Poller(fac, settings, reader=self.device)
        self.clock = Clock()
        self.ev = Evaluator(fac, clock=self.clock)

    async def read(self, advance: float = 400, **over: Any) -> None:
        self.device.values[HOST] = values(**over)
        await self.poll(advance)

    async def poll(self, advance: float = 400) -> None:
        await _poll(self.poller, self.fac)
        self.clock.t += advance
        await self.ev.run_once()


def rx(dbm: float) -> dict[str, Any]:
    return {RX: round(dbm * 100)}


# --- node without answer -----------------------------------------------------------------------


async def test_node_alarm_is_not_closed_by_a_failed_read_of_another_kind(
    fac: Factory,  # noqa: F811
    settings: Settings,
) -> None:
    node_id, _ = await _setup(fac)
    run = Run(fac, settings, Refusing())
    await run.poll()  # never answered
    await run.poll()
    assert list(await _alerts(fac, node_id)) == ["status:active"]
    for kind in (ErrorKind.AUTH_FAILURE, ErrorKind.PROTOCOL, ErrorKind.TIMEOUT):
        run.device.kind = kind  # type: ignore[attr-defined]
        await run.poll()
        assert list(await _alerts(fac, node_id)) == ["status:active"], kind
    run.device.kind = None  # type: ignore[attr-defined]
    await run.read()  # an answer: this is the evidence that closes it
    alerts = await _alerts(fac, node_id)
    assert list(alerts) == ["status:resolved"]
    assert await _events(fac, alerts["status:resolved"].id) == ["opened", "resolved"]


# --- hysteresis --------------------------------------------------------------------------------


async def test_only_the_direction_that_opened_holds_the_alarm(
    fac: Factory,  # noqa: F811
    settings: Settings,
) -> None:
    node_id, _ = await _setup(fac)
    run = Run(fac, settings)
    await run.read(**rx(-24))
    await run.read(**rx(-24))
    assert list(await _alerts(fac, node_id)) == ["optic.rx_power:active"]
    # -1.5 dBm is far above the low recovery (-19). It is inside the recovery band of the HIGH
    # rule (-2), which never fired: that rule must not keep the «low» alarm open.
    await run.read(**rx(-1.5))
    assert list(await _alerts(fac, node_id)) == ["optic.rx_power:resolved"]


# --- minimum duration --------------------------------------------------------------------------


async def test_one_reading_does_not_prove_a_breach_lasted(
    fac: Factory,  # noqa: F811
    settings: Settings,
) -> None:
    node_id, _ = await _setup(fac, interval=300)
    run = Run(fac, settings)
    await run.read(advance=0, **rx(-24))
    for _ in range(3):  # the evaluator wakes again with nothing new read
        run.clock.t += 200
        await run.ev.run_once()
    assert await _alerts(fac, node_id) == {}
    await run.read(advance=0, **rx(-24))  # the second reading confirms it, 600 s later
    assert list(await _alerts(fac, node_id)) == ["optic.rx_power:active"]


async def test_a_gap_without_readings_restarts_the_minimum_duration(
    fac: Factory,  # noqa: F811
    settings: Settings,
) -> None:
    node_id, _ = await _setup(fac)
    run = Run(fac, settings)
    await run.read(advance=0, **rx(-24))
    async with fac() as db:  # nothing read for an hour
        await db.execute(
            update(MonitoredItem).values(
                last_at=MonitoredItem.last_at - timedelta(hours=1),
                last_polled_at=MonitoredItem.last_polled_at - timedelta(hours=1),
            )
        )
        await db.commit()
    run.clock.t = _wall() + 400
    await run.ev.run_once()
    await run.read(advance=0, **rx(-24))
    assert await _alerts(fac, node_id) == {}  # it starts counting again


def _wall() -> float:
    import time

    return time.time()


# --- silence, errors and deactivation ----------------------------------------------------------


async def test_silence_and_errors_leave_the_alarm_and_deactivation_is_not_a_recovery(
    fac: Factory,  # noqa: F811
    settings: Settings,
) -> None:
    node_id, ids = await _setup(fac)
    run = Run(fac, settings)
    await run.read(**rx(-24))
    await run.read(**rx(-24))
    run.device.values.pop(HOST)  # the device stops answering
    await run.poll()
    await run.poll()
    alerts = await _alerts(fac, node_id)
    assert "optic.rx_power:active" in alerts
    assert alerts["optic.rx_power:active"].value == -24.0
    async with fac() as db:
        await db.execute(
            update(MonitoredItem)
            .where(MonitoredItem.catalog_item_id == ids["optic.rx_power"])
            .values(enabled=False)
        )
        await db.commit()
    await run.ev.run_once()
    alert_id = alerts["optic.rx_power:active"].id
    async with fac() as db:
        said = (
            await db.execute(
                text(
                    "SELECT payload->>'reason' FROM alert_event "
                    "WHERE alert_id = :a AND kind = 'resolved'"
                ),
                {"a": alert_id},
            )
        ).scalar_one()
    assert said == "el ítem ya no se monitorea"


# --- linkDown trap -------------------------------------------------------------------------------


async def test_a_later_reading_of_the_port_up_closes_a_link_down_trap_alarm(
    fac: Factory,  # noqa: F811
    settings: Settings,
) -> None:
    node_id, ids = await _setup(fac)
    async with fac() as db:
        port = NodeComponent(
            node_id=node_id, kind="interface", key="GigabitEthernet0/0/1", snmp_index="1", attrs={}
        )
        db.add(port)
        await db.flush()
        await db.execute(
            text("UPDATE catalog_item SET component_id = :c WHERE id = :i"),
            {"c": port.id, "i": ids["if.oper_status"]},
        )
        await db.commit()
    run = Run(fac, settings)
    await run.read(**{OPER: 1})  # read BEFORE the trap: proves nothing about it
    pipe = TrapPipeline(fac, settings)
    async with fac() as db:
        node = await db.get(Node, node_id)
        assert node is not None
        await pipe._link(db, _link_down(), node_id, node.label)
        await db.commit()
    key = f"trap:{node_id}:link:1"
    await run.ev.run_once()
    assert (await _by_key(fac, key)).state == "active"
    await run.read(**{OPER: 2})
    assert (await _by_key(fac, key)).state == "active"
    await run.read(**{OPER: 1})
    closed = await _by_key(fac, key)
    assert (closed.state, closed.resolved_by) == ("resolved", "auto")


def _link_down() -> Any:
    from ztnms.modules.alerting import traps

    return traps.Decoded(
        1, "x", False, 1, 1, traps.LINK_DOWN, [traps.Varbind(f"{traps.IF_INDEX}.1", "1", "Integer")]
    )


async def _by_key(fac: Factory, key: str) -> Alert:  # noqa: F811
    async with fac() as db:
        return (await db.execute(select(Alert).where(Alert.dedup_key == key))).scalar_one()


# --- what the home page and the chat say, step by step -----------------------------------------


async def _in_dbm(fac: Factory, ids: dict[str, int]) -> None:  # noqa: F811
    async with fac() as db:
        await db.execute(
            text("UPDATE catalog_item SET unit = 'dBm' WHERE id = :i"),
            {"i": ids["optic.rx_power"]},
        )
        await db.commit()


async def _said(fac: Factory, alert_id: int) -> condition.Condition:  # noqa: F811
    async with fac() as db:
        alert = await db.get(Alert, alert_id)
        assert alert is not None
        found = await condition.assess(db, alert, datetime.now(UTC))
        assert found is not None
        return found


async def test_the_optic_cycle_says_the_same_the_evaluator_does(
    fac: Factory,  # noqa: F811
    settings: Settings,
) -> None:
    node_id, ids = await _setup(fac)
    await _in_dbm(fac, ids)
    run = Run(fac, settings)
    await run.read(**rx(-24.3))
    await run.read(**rx(-24.3))
    alert = (await _alerts(fac, node_id))["optic.rx_power:active"]
    first = await _said(fac, alert.id)
    assert first.state == "ongoing"
    assert first.now.startswith("Sigue baja: -24.3 dBm el ")
    assert "cierra con -19 dBm o más" in first.now
    assert "sin cambio" in (first.trend or "")

    steps = [
        (-26.0, "Empeoró: sigue baja: -26 dBm", "-24.3 dBm"),
        (-22.0, "Mejoró, pero sigue baja: -22 dBm", "-26 dBm"),
        (-19.5, "Mejoró, pero sigue baja: -19.5 dBm", "-22 dBm"),  # between -20 and -19
    ]
    for value, head, before in steps:
        await run.read(**rx(value))
        assert list(await _alerts(fac, node_id)) == ["optic.rx_power:active"]
        said = await _said(fac, alert.id)
        assert said.state == "ongoing"
        assert said.now.startswith(head), said.now
        assert before in (said.trend or "")
        assert "Al abrir la alarma: -24.3 dBm" in (said.trend or "")
    assert "Ya no cruza el límite de apertura (-20 dBm)" in said.now
    assert await _events(fac, alert.id) == ["opened"]

    await run.read(**rx(-18))
    closed = (await _alerts(fac, node_id))["optic.rx_power:resolved"]
    assert closed.id == alert.id
    assert await _events(fac, alert.id) == ["opened", "resolved"]
    said = await _said(fac, alert.id)
    assert said.state == "recovered"
    assert said.now.startswith("Se recuperó: -18 dBm, lectura del ")
    assert said.trend is not None
    assert "Abrió con -24.3 dBm" in said.trend
    assert "cerró con -18 dBm" in said.trend
    assert ids  # the samples of every step stay as the history of the values
    async with fac() as db:
        kept = await db.execute(
            text("SELECT value FROM sample WHERE item_id = :i ORDER BY time"),
            {"i": ids["optic.rx_power"]},
        )
        assert [v for (v,) in kept] == [-24.3, -24.3, -26.0, -22.0, -19.5, -18.0]


async def test_what_is_said_without_readings_or_without_a_way_to_close(
    fac: Factory,  # noqa: F811
    settings: Settings,
) -> None:
    node_id, ids = await _setup(fac)
    await _in_dbm(fac, ids)
    run = Run(fac, settings)
    await run.read(**rx(-24))
    await run.read(**rx(-24))
    alert = (await _alerts(fac, node_id))["optic.rx_power:active"]

    run.device.values.pop(HOST)
    await run.poll()
    said = await _said(fac, alert.id)
    assert said.state == "unknown"
    assert said.now.startswith("No se puede saber desde el ")
    assert "-24 dBm" in said.now
    assert "tiempo de espera agotado" in said.now

    async with fac() as db:  # a recovered reading the evaluator has not seen yet
        await db.execute(update(MonitoredItem).values(last_error=None, last_value=-10))
        await db.commit()
    assert (await _said(fac, alert.id)).now.startswith("Se recuperó: -10 dBm")

    async with fac() as db:  # the operator removes every rule of this side
        for severity, op in (("warning", "lt"), ("critical", "lt"), ("warning", "gt")):
            db.add(
                AlertRule(
                    name="sin regla", metric_key="optic.rx_power", scope_kind="item",
                    scope_id=ids["optic.rx_power"], op=op, severity=severity, enabled=False,
                )
            )  # fmt: skip
        await db.commit()
    said = await _said(fac, alert.id)
    assert said.state == "unknown"
    assert "no hay una regla vigente" in said.now

    async with fac() as db:  # an alert nobody opened through the evaluator, like a fixture's
        await db.execute(update(Alert).where(Alert.id == alert.id).values(dedup_key="x:y"))
        await db.execute(update(MonitoredItem).values(enabled=False))
        await db.commit()
    await run.ev.run_once()
    assert list(await _alerts(fac, node_id)) == ["y:active"]
    said = await _said(fac, alert.id)
    assert "el evaluador no revisa esta alarma" in said.now
    assert "desactivado" in said.now


async def test_closed_for_another_reason_is_not_told_as_a_recovery(
    fac: Factory,  # noqa: F811
    settings: Settings,
) -> None:
    node_id, ids = await _setup(fac)
    run = Run(fac, settings)
    await run.read(**{OPER: 2})
    alert = (await _alerts(fac, node_id))["if.oper_status:active"]
    assert (await _said(fac, alert.id)).now.startswith("Sigue «down»")
    async with fac() as db:
        await db.execute(
            update(MonitoredItem)
            .where(MonitoredItem.catalog_item_id == ids["if.oper_status"])
            .values(enabled=False)
        )
        await db.commit()
    assert "sin que conste una recuperación" in (await _said(fac, alert.id)).now
    await run.ev.run_once()
    said = await _said(fac, alert.id)
    assert said.state == "closed"
    assert said.now.startswith("No consta que se recuperara")
    assert "el ítem ya no se monitorea" in said.now


async def test_a_critical_alarm_says_what_closes_it_and_which_rule_opened_it(
    fac: Factory,  # noqa: F811
    settings: Settings,
) -> None:
    node_id, ids = await _setup(fac)
    await _in_dbm(fac, ids)
    run = Run(fac, settings)
    await run.read(**rx(-32))  # light lost: critical at once, closes only past the warning's -19
    alert = (await _alerts(fac, node_id))["optic.rx_power:active"]
    assert alert.severity == "critical"
    assert "cierra con -19 dBm o más" in (await _said(fac, alert.id)).now
    await run.read(**rx(-24))
    now = (await _alerts(fac, node_id))["optic.rx_power:active"]
    assert (now.severity, now.rule_key) == ("warning", "default:optic-rx-low")
    async with fac() as db:
        assert await condition.opening_rule(db, now) == "default:optic-rx-lost"
