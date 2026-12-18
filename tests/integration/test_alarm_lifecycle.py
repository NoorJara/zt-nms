# ruff: noqa: F811 - the imported fixture is the parameter of every test
# ruff: noqa: RUF001 - the screens write a real minus sign
"""Opening, re-evaluation and recovery of alarms, through the real poller store, the real
evaluator and the real trap pipeline: what closes an alarm is a reading that proves the recovery,
never silence, an error or the hysteresis of a rule that did not open it."""

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select, text, update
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
from tests.integration.test_trapd import dgram
from ztnms.core import alert_closure as closure
from ztnms.core import dashboard
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.models import (
    Alert,
    AlertRule,
    CatalogItem,
    MonitoredItem,
    Node,
    NodeComponent,
    TrapRule,
)
from ztnms.core.roles import UserRole
from ztnms.modules.ai import brief, chat, diagnosis, tools
from ztnms.modules.alerting import condition, loop_incidents, service, trap_engine, traps
from ztnms.modules.alerting.evaluator import Evaluator
from ztnms.modules.alerting.trapd import TrapPipeline
from ztnms.modules.poller import runner
from ztnms.modules.poller.worker import Poller
from ztnms.modules.snmp.client import ErrorKind

Factory = async_sessionmaker[AsyncSession]
OPER4 = "1.3.6.1.2.1.2.2.1.8.4"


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
        fac: Factory,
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
    fac: Factory,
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
    fac: Factory,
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
    fac: Factory,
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
    fac: Factory,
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
    return time.time()


# --- silence, errors and deactivation ----------------------------------------------------------


async def test_silence_and_errors_leave_the_alarm_and_deactivation_is_not_a_recovery(
    fac: Factory,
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
    assert said == "se desactivó el ítem"


# --- linkDown trap -------------------------------------------------------------------------------


async def test_a_later_reading_of_the_port_up_closes_a_link_down_trap_alarm(
    fac: Factory,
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
    return traps.Decoded(
        1, "x", False, 1, 1, traps.LINK_DOWN, [traps.Varbind(f"{traps.IF_INDEX}.1", "1", "Integer")]
    )


async def _by_key(fac: Factory, key: str) -> Alert:
    async with fac() as db:
        return (await db.execute(select(Alert).where(Alert.dedup_key == key))).scalar_one()


# --- what the home page and the chat say, step by step -----------------------------------------


async def _in_dbm(fac: Factory, ids: dict[str, int]) -> None:
    async with fac() as db:
        await db.execute(
            text("UPDATE catalog_item SET unit = 'dBm' WHERE id = :i"),
            {"i": ids["optic.rx_power"]},
        )
        await db.commit()


async def _said(fac: Factory, alert_id: int) -> condition.Condition:
    async with fac() as db:
        alert = await db.get(Alert, alert_id)
        assert alert is not None
        found = await condition.assess(db, alert, datetime.now(UTC))
        assert found is not None
        return found


async def test_the_optic_cycle_says_the_same_the_evaluator_does(
    fac: Factory,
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
    assert first.now.startswith(
        "RX sigue en −24,3 dBm. Alarma en aviso. Faltan 5,3 dB para alcanzar el cierre en −19 dBm."
    )
    assert "sin cambio" in (first.trend or "")

    steps = [
        (-26.0, "RX empeoró a −26 dBm. Alarma en aviso. Faltan 7 dB", "−24,3 dBm"),
        (-22.0, "RX mejoró a −22 dBm. Alarma en aviso. Faltan 3 dB", "−26 dBm"),
        (
            -19.5,  # between -20 and -19
            "RX mejoró a −19,5 dBm. Alarma en aviso. Faltan 0,5 dB para alcanzar el cierre en "
            "−19 dBm.",
            "−22 dBm",
        ),
    ]
    for value, head, before in steps:
        await run.read(**rx(value))
        assert list(await _alerts(fac, node_id)) == ["optic.rx_power:active"]
        said = await _said(fac, alert.id)
        assert said.state == "ongoing"
        assert said.now.startswith(head), said.now
        assert before in (said.trend or "")
        assert "Al abrir la alarma: −24,3 dBm" in (said.trend or "")
    assert await _events(fac, alert.id) == ["opened"]

    await run.read(**rx(-18))
    closed = (await _alerts(fac, node_id))["optic.rx_power:resolved"]
    assert closed.id == alert.id
    assert await _events(fac, alert.id) == ["opened", "resolved"]
    said = await _said(fac, alert.id)
    assert said.state == "recovered"
    assert said.now.startswith("Recuperación confirmada por sondeo: RX −18 dBm, lectura del ")
    assert said.trend is not None
    assert "Abrió con −24,3 dBm" in said.trend
    assert "cerró con −18 dBm" in said.trend
    assert ids  # the samples of every step stay as the history of the values
    async with fac() as db:
        kept = await db.execute(
            text("SELECT value FROM sample WHERE item_id = :i ORDER BY time"),
            {"i": ids["optic.rx_power"]},
        )
        assert [v for (v,) in kept] == [-24.3, -24.3, -26.0, -22.0, -19.5, -18.0]


async def test_what_is_said_without_readings_or_without_a_way_to_close(
    fac: Factory,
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
    assert "−24 dBm" in said.now
    assert "tiempo de espera agotado" in said.now
    assert "Alarma en aviso." in said.now
    assert "Con esa última lectura faltaban 5 dB para el cierre en −19 dBm" in said.now

    async with fac() as db:  # a recovered reading the evaluator has not seen yet
        await db.execute(update(MonitoredItem).values(last_error=None, last_value=-10))
        await db.commit()
    assert "(−10 dBm) cumple el criterio de cierre" in (await _said(fac, alert.id)).now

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
    assert said.state == "recovered"  # that unseen reading meets what held it
    assert "La configuración cambió (se desactivó la regla" in said.now
    assert "como recuperación confirmada por sondeo" in said.now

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
    fac: Factory,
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
    assert said.now.startswith("Cerrada sin recuperación confirmada")
    assert "se desactivó el ítem" in said.now


async def test_a_critical_alarm_says_what_closes_it_and_which_rule_opened_it(
    fac: Factory,
    settings: Settings,
) -> None:
    node_id, ids = await _setup(fac)
    await _in_dbm(fac, ids)
    run = Run(fac, settings)
    await run.read(**rx(-32))  # light lost: critical at once, closes only past the warning's -19
    alert = (await _alerts(fac, node_id))["optic.rx_power:active"]
    assert alert.severity == "critical"
    assert (
        "RX sigue en −32 dBm. Alarma crítica. Faltan 13 dB para alcanzar el cierre en −19 dBm"
        in (await _said(fac, alert.id)).now
    )
    await run.read(**rx(-24))
    now = (await _alerts(fac, node_id))["optic.rx_power:active"]
    assert (now.severity, now.rule_key) == ("warning", "default:optic-rx-low")
    async with fac() as db:
        assert await service.opening_rule(db, now) == "default:optic-rx-lost"


# --- why it was closed (ADR-091) ---------------------------------------------------------------


async def _reason(fac: Factory, alert_id: int) -> str:
    async with fac() as db:
        return str(
            (
                await db.execute(
                    text(
                        "SELECT payload->>'reason' FROM alert_event "
                        "WHERE alert_id = :a AND kind = 'resolved'"
                    ),
                    {"a": alert_id},
                )
            ).scalar_one()
        )


async def _shown(fac: Factory, settings: Settings, alert_id: int) -> dict[str, str]:
    """The activity label, the home summary and the chat answer for one alarm."""
    async with fac() as db:
        alert = await db.get(Alert, alert_id)
        assert alert is not None
        ctx = tools.Ctx(
            db, UserRole.ADMIN,
            {"alerting.view": UserRole.VIEWER, "core.inventory.view": UserRole.VIEWER},
            frozenset({"alerting", "ai"}), settings=settings,
        )  # fmt: skip
        said = await brief.of_alert(ctx, alert)
        answer = await chat.alert_answer(ctx, alert)
        activity = [
            i for i in await dashboard.recent_activity(db)
            if i["alert_id"] == alert_id and i["kind"] == "resolved"
        ]  # fmt: skip
    return {
        "activity": f"{activity[0]['type']} · {activity[0]['what']}" if activity else "",
        "home": next(line.text for line in said.lines if line.key == "now"),
        "chat": " ".join(c.text for c in answer.claims),
    }


async def _low_rx(
    fac: Factory,
    settings: Settings,
    *custom: AlertRule,
) -> tuple[Run, int, dict[str, int]]:
    node_id, ids = await _setup(fac)
    await _in_dbm(fac, ids)
    if custom:
        async with fac() as db:
            for rule in custom:
                rule.scope_kind, rule.scope_id = "item", ids["optic.rx_power"]
                db.add(rule)
            await db.commit()
    run = Run(fac, settings)
    await run.read(**rx(-24))
    await run.read(**rx(-24))
    alert = (await _alerts(fac, node_id))["optic.rx_power:active"]
    return run, alert.id, ids


def _own(trigger: float = -20, recover: float = -19) -> AlertRule:
    return AlertRule(
        name="RX propia", metric_key="optic.rx_power", op="lt", trigger=trigger,
        recover=recover, severity="warning", for_s=0,
    )  # fmt: skip


async def _check_config(
    fac: Factory,
    settings: Settings,
    alert_id: int,
    action: str,
) -> None:
    reason = await _reason(fac, alert_id)
    assert reason.startswith("cambio de configuración: "), reason
    assert action in reason
    shown = await _shown(fac, settings, alert_id)
    assert shown["activity"].startswith("Cierre por configuración · "), shown
    for where, said in shown.items():
        assert action in said, (where, said)
        assert "Recuperación confirmada" not in said, (where, said)
        assert "recuperación confirmada por sondeo" not in said, (where, said)


async def test_relaxing_the_threshold_closes_as_a_change_of_configuration(
    fac: Factory,
    settings: Settings,
) -> None:
    run, alert_id, _ = await _low_rx(fac, settings, _own())
    async with fac() as db:
        await db.execute(update(AlertRule).values(trigger=-26, recover=-25))
        await db.commit()
    await run.ev.run_once()  # no new reading needed: the rules changed
    await _check_config(fac, settings, alert_id, "se cambió la regla «RX propia»")
    assert "−24 dBm" in (await _shown(fac, settings, alert_id))["home"]


async def test_replacing_the_default_rule_by_a_looser_one_is_told(
    fac: Factory,
    settings: Settings,
) -> None:
    run, alert_id, ids = await _low_rx(fac, settings)
    async with fac() as db:
        looser = _own(-26, -25)
        looser.scope_kind, looser.scope_id = "item", ids["optic.rx_power"]
        db.add(looser)
        await db.commit()
    await run.read(**rx(-24))
    await _check_config(fac, settings, alert_id, "se reemplazó la regla «Potencia Rx baja»")


async def test_disabling_one_side_closes_as_a_change_of_configuration(
    fac: Factory,
    settings: Settings,
) -> None:
    run, alert_id, ids = await _low_rx(fac, settings)  # the «high» rule stays in force
    async with fac() as db:
        for severity in ("warning", "critical"):
            db.add(
                AlertRule(
                    name="apagada", metric_key="optic.rx_power", scope_kind="item",
                    scope_id=ids["optic.rx_power"], op="lt", severity=severity, enabled=False,
                )
            )  # fmt: skip
        await db.commit()
    await run.read(**rx(-24))
    await _check_config(fac, settings, alert_id, "se desactivó la regla «Potencia Rx baja»")


async def test_deleting_the_rule_closes_as_a_change_of_configuration(
    fac: Factory,
    settings: Settings,
) -> None:
    run, alert_id, _ = await _low_rx(fac, settings, _own(-15, -14))
    async with fac() as db:
        await db.execute(delete(AlertRule))  # the default (-20) takes the slot
        await db.commit()
    await run.read(**rx(-17))  # fine for the default, still low for the deleted rule
    await _check_config(fac, settings, alert_id, "se eliminó la regla «RX propia»")


async def test_a_reading_that_meets_the_criterion_stays_a_recovery_even_if_rules_moved(
    fac: Factory,
    settings: Settings,
) -> None:
    run, alert_id, _ = await _low_rx(fac, settings, _own())
    async with fac() as db:
        await db.execute(update(AlertRule).values(trigger=-26, recover=-25))
        await db.commit()
    await run.read(**rx(-15))  # also past what held it (-19)
    assert await _reason(fac, alert_id) == "recuperación confirmada por sondeo"
    shown = await _shown(fac, settings, alert_id)
    assert shown["activity"].startswith("Recuperación confirmada · ")
    assert shown["home"].startswith("Recuperación confirmada por sondeo: RX −15 dBm")


async def test_deactivating_the_item_is_told_as_that_action(
    fac: Factory,
    settings: Settings,
) -> None:
    run, alert_id, ids = await _low_rx(fac, settings)
    async with fac() as db:
        await db.execute(
            update(MonitoredItem)
            .where(MonitoredItem.catalog_item_id == ids["optic.rx_power"])
            .values(enabled=False)
        )
        await db.commit()
    await run.ev.run_once()
    assert await _reason(fac, alert_id) == "se desactivó el ítem"
    shown = await _shown(fac, settings, alert_id)
    assert shown["activity"].startswith("Cierre por configuración · ")
    for said in shown.values():
        assert "se desactivó el ítem" in said


async def test_a_link_up_trap_is_a_notice_until_a_reading_confirms_it(
    fac: Factory,
    settings: Settings,
) -> None:
    node_id, ids = await _setup(fac)
    await _port(fac, node_id, ids)
    run = Run(fac, settings)
    pipe = TrapPipeline(fac, settings)
    await _trap(fac, pipe, node_id, up=False)
    await _trap(fac, pipe, node_id, up=True)
    alert = await _by_key(fac, f"trap:{node_id}:link:1")
    shown = await _shown(fac, settings, alert.id)
    assert shown["activity"].startswith("Recuperación notificada · ")
    for where in ("home", "chat"):
        assert "El equipo notificó que el enlace volvió" in shown[where]
        assert "No consta una lectura posterior del puerto que lo confirme" in shown[where]
    await run.read(**{OPER: 2})
    assert (
        "La lectura posterior no lo confirma: puerto «down»"
        in (await _shown(fac, settings, alert.id))["home"]
    )
    await run.read(**{OPER: 1})
    confirmed = (await _shown(fac, settings, alert.id))["home"]
    assert "Una lectura posterior lo confirma: puerto «up»" in confirmed
    assert await _reason(fac, alert.id) == "el equipo notificó que el enlace volvió (trap linkUp)"


async def _port(
    fac: Factory, node_id: int, ids: dict[str, int], index: str = "1",
    name: str = "GigabitEthernet0/0/1",
) -> int:  # fmt: skip
    async with fac() as db:
        port = NodeComponent(
            node_id=node_id, kind="interface", key=name, snmp_index=index, attrs={}
        )
        db.add(port)
        await db.flush()
        await db.execute(
            text("UPDATE catalog_item SET component_id = :c WHERE id = :i"),
            {"c": port.id, "i": ids["if.oper_status"]},
        )
        await db.commit()
        return port.id


async def _trap(fac: Factory, pipe: TrapPipeline, node_id: int, *, up: bool) -> None:
    decoded = _link_down()
    if up:
        decoded.trap_oid = traps.LINK_UP
    async with fac() as db:
        node = await db.get(Node, node_id)
        assert node is not None
        await pipe._link(db, decoded, node_id, node.label)
        await db.commit()


# --- a fall, a recovery and a second fall (ADR-091) --------------------------------------------


class FallsWhileRead(FakeDevice):
    """The port falls after the device answered and before the poller stores that answer."""

    after_answer: Callable[[], Awaitable[None]] | None = None

    async def __call__(self, job: runner.NodeJob) -> runner.Reading:
        reading = await super().__call__(job)
        if self.after_answer is not None:
            trap, self.after_answer = self.after_answer, None
            await trap()
        return reading


async def test_a_reading_asked_before_the_trap_and_stored_after_it_closes_nothing(
    fac: Factory, settings: Settings
) -> None:
    node_id, ids = await _setup(fac)
    await _port(fac, node_id, ids)
    pipe = TrapPipeline(fac, settings)
    device = FallsWhileRead()
    run = Run(fac, settings, device)
    device.after_answer = lambda: _trap(fac, pipe, node_id, up=False)
    await run.read(**{OPER: 1})  # «up», asked before the trap
    key = f"trap:{node_id}:link:1"
    alert = await _by_key(fac, key)
    assert alert.state == "active"
    async with fac() as db:
        mon = await db.scalar(
            select(MonitoredItem).where(MonitoredItem.catalog_item_id == ids["if.oper_status"])
        )
        assert mon is not None
        assert mon.last_at < datetime.fromisoformat(alert.detail["down_at"])
    assert (await _said(fac, alert.id)).state == "unknown"
    await run.read(**{OPER: 1})  # asked after it
    assert (await _by_key(fac, key)).state == "resolved"
    said = (await _said(fac, alert.id)).now
    assert said.startswith(
        "Recuperación confirmada por sondeo: puerto «up» en la consulta iniciada el "
    )
    assert "posterior al linkDown del " in said


async def test_a_reused_ifindex_keeps_the_alarm_and_is_said(
    fac: Factory, settings: Settings
) -> None:
    node_id, ids = await _setup(fac)
    first = await _port(fac, node_id, ids)
    pipe = TrapPipeline(fac, settings)
    run = Run(fac, settings)
    await _trap(fac, pipe, node_id, up=False)
    key = f"trap:{node_id}:link:1"
    alert = await _by_key(fac, key)
    # a rediscovery: the interface moved to ifIndex 9 and another one now has ifIndex 1
    async with fac() as db:
        await db.execute(
            text("UPDATE node_component SET snmp_index = '9' WHERE id = :c"), {"c": first}
        )
        await db.commit()
    await _port(fac, node_id, ids, "1", "Vlanif999")  # the polled item now reads this one
    await run.read(**{OPER: 1})
    assert (await _by_key(fac, key)).state == "active"
    said = await _said(fac, alert.id)
    assert said.state == "unknown"
    assert "el ifIndex 1 era de GigabitEthernet0/0/1" in said.now
    assert "Vlanif999" in said.now
    await _trap(fac, pipe, node_id, up=True)  # a linkUp of the new owner of the index
    assert (await _by_key(fac, key)).state == "active"
    await _trap(fac, pipe, node_id, up=False)  # and its own fall is its own alarm
    async with fac() as db:
        rows = (
            await db.scalars(select(Alert).where(Alert.node_id == node_id, Alert.source == "trap"))
        ).all()
    assert sorted(a.detail["interface"] for a in rows if a.state == "active") == [
        "GigabitEthernet0/0/1",
        "Vlanif999",
    ]


async def test_down_recovered_down_again_within_the_window_and_repeats_grouped(
    fac: Factory, settings: Settings
) -> None:
    node_id, ids = await _setup(fac)
    await _port(fac, node_id, ids, "3", "GigabitEthernet0/0/3")
    async with fac() as db:
        cred = await inv.save_credential(
            db, SecretBox(settings.secret_key), credential=None, name="tp-trap",
            version=inv.SnmpVersion.V2C, community="zt-trap-lab", use_for_traps=True,
        )  # fmt: skip
        await db.execute(update(Node).where(Node.id == node_id).values(snmp_credential_id=cred.id))
        await db.commit()
    pipe = TrapPipeline(fac, settings)
    run = Run(fac, settings)
    key = f"trap:{node_id}:link:3"

    async def alarms() -> list[Alert]:
        async with fac() as db:
            return list(
                await db.scalars(select(Alert).where(Alert.dedup_key == key).order_by(Alert.id))
            )

    try:
        assert settings.trap_dedup_s == 30
        started = time.monotonic()
        first_fall = dgram(ip=HOST)
        await pipe.process([first_fall])
        assert [a.state for a in await alarms()] == ["active"]
        # repeated while open: one incident, with the time of the last repetition
        await run.read(**{OPER: 2})
        again = dgram(ip=HOST)
        await pipe.process([again, dgram(ip=HOST)])
        (only,) = await alarms()
        assert datetime.fromisoformat(only.detail["down_at"]).timestamp() >= again.at - 0.001
        assert pipe.stats.duplicates == 2
        await run.ev.run_once()  # the reading before the repetition proves nothing
        assert [a.state for a in await alarms()] == ["active"]
        await run.read(**{OPER: 1})
        assert [a.state for a in await alarms()] == ["resolved"]
        # a retransmission of an old notification is not a new fall
        await pipe.process([replace(first_fall, at=time.time())])
        assert [a.state for a in await alarms()] == ["resolved"]
        # a new linkDown inside the window opens a new alarm
        await pipe.process([dgram(ip=HOST)])
        assert [a.state for a in await alarms()] == ["resolved", "active"]
        await pipe.process([dgram(ip=HOST)])  # ...and its repetitions are grouped again
        assert [a.state for a in await alarms()] == ["resolved", "active"]
        assert time.monotonic() - started < settings.trap_dedup_s
    finally:
        async with fac() as db:
            await db.execute(
                text(
                    "UPDATE node SET snmp_credential_id = NULL WHERE snmp_credential_id IN "
                    "(SELECT id FROM snmp_credential WHERE name = 'tp-trap')"
                )
            )
            await db.execute(text("DELETE FROM snmp_credential WHERE name = 'tp-trap'"))
            await db.commit()


# --- the optic, in the operator's words (ADR-091, finding 7) ------------------------------------


async def test_home_and_chat_say_the_rx_the_severity_and_what_is_missing(
    fac: Factory, settings: Settings
) -> None:
    run, alert_id, _ = await _low_rx(fac, settings)
    await run.read(**rx(-22))
    await run.read(**rx(-19.5))
    wanted = (
        "RX mejoró a −19,5 dBm. Alarma en aviso. Faltan 0,5 dB para alcanzar el cierre en −19 dBm."
    )
    shown = await _shown(fac, settings, alert_id)
    assert shown["home"].startswith(wanted)
    assert f"Condición técnica: {wanted}" in shown["chat"]
    async with fac() as db:
        alert = await db.get(Alert, alert_id)
        assert alert is not None
        assert alert.severity == "warning"
        ctx = tools.Ctx(
            db, UserRole.ADMIN,
            {"alerting.view": UserRole.VIEWER, "core.inventory.view": UserRole.VIEWER},
            frozenset({"alerting", "ai"}), settings=settings,
        )  # fmt: skip
        found = await diagnosis.subject(ctx, alert)
        answer = await diagnosis.diagnose(ctx, None, found, "¿sigue baja?", model=False)
        assert answer.summary.startswith(wanted)
        trend = next(x.text for x in (await brief.of_alert(ctx, alert)).lines if x.key == "trend")
    assert "mejoró: −22 dBm" in trend


async def test_a_reading_exactly_at_the_limit_closes_and_just_short_of_it_does_not(
    fac: Factory, settings: Settings
) -> None:
    run, alert_id, _ = await _low_rx(fac, settings)
    await run.read(**rx(-19.01))
    said = await _said(fac, alert_id)
    assert said.state == "ongoing"
    assert "Faltan 0,01 dB para alcanzar el cierre en −19 dBm" in said.now
    await run.read(**rx(-19))
    closed = await _said(fac, alert_id)
    assert closed.state == "recovered"
    assert closed.now.startswith("Recuperación confirmada por sondeo: RX −19 dBm")


async def test_a_long_reason_is_shown_whole(fac: Factory, settings: Settings) -> None:
    names = [_own(-20, -19), _own(-23, -22)]
    names[0].name = "Umbral de aviso de la óptica de acceso del anillo norte, tramo sintético uno"
    names[1].name = "Umbral crítico de la óptica de acceso del anillo norte, tramo sintético dos"
    names[1].severity = "critical"
    run, alert_id, _ = await _low_rx(fac, settings, *names)
    async with fac() as db:
        await db.execute(update(AlertRule).values(trigger=-30, recover=-29))
        await db.commit()
    await run.ev.run_once()
    reason = await _reason(fac, alert_id)
    assert all(n.name in reason for n in names)
    shown = await _shown(fac, settings, alert_id)
    for where, said in shown.items():
        assert reason in said, (where, said)


# --- the receiver and the evaluator on the same ports (ADR-091 addendum) ------------------------


async def _two_ports(fac: Factory, settings: Settings) -> tuple[int, TrapPipeline, Run]:
    node_id, ids = await _setup(fac)
    await _port(fac, node_id, ids, "3", "GigabitEthernet0/0/3")
    async with fac() as db:
        port = NodeComponent(
            node_id=node_id, kind="interface", key="GigabitEthernet0/0/4", snmp_index="4",
            attrs={},
        )  # fmt: skip
        db.add(port)
        await db.flush()
        item = CatalogItem(
            node_id=node_id, component_id=port.id, category="x", metric_key="if.oper_status",
            instance=port.key, oid=OPER4, value_type="enum", suggested_interval_s=60, attrs={},
        )  # fmt: skip
        db.add(item)
        await db.flush()
        db.add(MonitoredItem(catalog_item_id=item.id, interval_s=60, enabled=True, origin="auto"))
        cred = await inv.save_credential(
            db, SecretBox(settings.secret_key), credential=None, name="tp-trap",
            version=inv.SnmpVersion.V2C, community="zt-trap-lab", use_for_traps=True,
        )  # fmt: skip
        await db.execute(update(Node).where(Node.id == node_id).values(snmp_credential_id=cred.id))
        await db.commit()
    pipe = TrapPipeline(fac, settings)
    return node_id, pipe, Run(fac, settings)


async def _trap_events(fac: Factory, node_id: int) -> int:
    async with fac() as db:
        return int(
            (
                await db.execute(
                    text("SELECT count(*) FROM alert_event WHERE kind = 'trap' AND node_id = :n"),
                    {"n": node_id},
                )
            ).scalar_one()
        )


async def _link_alarms(fac: Factory, node_id: int) -> list[tuple[str, str]]:
    async with fac() as db:
        rows = await db.scalars(
            select(Alert).where(Alert.node_id == node_id, Alert.source == "trap").order_by(Alert.id)
        )
        return [(a.detail["interface"], a.state) for a in rows]


async def _drop_credential(fac: Factory) -> None:
    async with fac() as db:
        await db.execute(
            text(
                "UPDATE node SET snmp_credential_id = NULL WHERE snmp_credential_id IN "
                "(SELECT id FROM snmp_credential WHERE name = 'tp-trap')"
            )
        )
        await db.execute(text("DELETE FROM snmp_credential WHERE name = 'tp-trap'"))
        await db.commit()


LOCK_WAIT_S = 20


async def _until_blocked_by(fac: Factory, holder: int, other: asyncio.Task[Any]) -> None:
    """Wait until another backend is really waiting for a row lock that ``holder`` has."""
    deadline = time.monotonic() + LOCK_WAIT_S
    while time.monotonic() < deadline:
        assert not other.done(), "the evaluator finished without waiting for the locked row"
        async with fac() as db:
            waiting = (
                await db.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock' "
                        "AND CAST(:holder AS integer) = ANY(pg_blocking_pids(pid)) "
                        "AND query ILIKE '%FROM alert %FOR UPDATE%'"
                    ),
                    {"holder": holder},
                )
            ).scalar_one()
        if waiting:
            return
        await asyncio.sleep(0.05)
    pytest.fail(f"the evaluator did not wait for the lock within {LOCK_WAIT_S} s")


async def _traps_by_port(fac: Factory, node_id: int) -> dict[str, int]:
    """Stored linkDown receptions of the node, by the ifIndex each one names."""
    async with fac() as db:
        rows = await db.execute(
            text(
                "SELECT v->>'value' AS ifindex, count(*) AS total FROM alert_event e, "
                "jsonb_array_elements(e.payload->'varbinds') v "
                "WHERE e.kind = 'trap' AND e.node_id = :n AND v->>'oid' LIKE :oid "
                "GROUP BY 1"
            ),
            {"n": node_id, "oid": f"{traps.IF_INDEX}.%"},
        )
        return {r.ifindex: int(r.total) for r in rows}


async def test_a_batch_in_the_opposite_order_of_the_evaluator_loses_nothing(
    fac: Factory, settings: Settings
) -> None:
    node_id, pipe, run = await _two_ports(fac, settings)
    tasks: list[asyncio.Task[Any]] = []
    go_on = asyncio.Event()
    try:
        await pipe.process([dgram(ip=HOST, ifindex=3), dgram(ip=HOST, ifindex=4)])
        run.device.values[HOST] = values(**{OPER: 1, OPER4: 1})
        await _poll(run.poller, fac)  # both ports read up after those falls, not judged yet
        assert await _link_alarms(fac, node_id) == [
            ("GigabitEthernet0/0/3", "active"),
            ("GigabitEthernet0/0/4", "active"),
        ]
        pipe.dedup.clear()
        pipe.link_state.clear()
        record, locked = pipe._link, asyncio.Event()
        holder: list[int] = []

        async def pause_after_the_first(db: AsyncSession, *args: Any, **kwargs: Any) -> None:
            await record(db, *args, **kwargs)
            if not locked.is_set():  # the batch now holds the row of port 4
                holder.append((await db.execute(text("SELECT pg_backend_pid()"))).scalar_one())
                locked.set()
                await go_on.wait()

        pipe._link = pause_after_the_first  # type: ignore[method-assign]
        # port 4 falls again, then port 3: the opposite of the order the evaluator takes them
        batch = [dgram(ip=HOST, ifindex=4), dgram(ip=HOST, ifindex=3)]
        receiving = asyncio.create_task(pipe.process(batch))
        tasks.append(receiving)
        await asyncio.wait_for(locked.wait(), LOCK_WAIT_S)
        judging = asyncio.create_task(run.ev.run_once())
        tasks.append(judging)
        await _until_blocked_by(fac, holder[0], judging)
        go_on.set()
        await asyncio.wait_for(receiving, LOCK_WAIT_S)
        stats = await asyncio.wait_for(judging, LOCK_WAIT_S)
        assert stats.errors == 0
        # every trap sent is stored: the two that opened the incidents and the two of the batch
        assert await _traps_by_port(fac, node_id) == {"3": 2, "4": 2}
        assert await _link_alarms(fac, node_id) == [
            ("GigabitEthernet0/0/3", "resolved"),  # closed by the evaluator before it waited
            ("GigabitEthernet0/0/4", "active"),  # its new fall holds it open
            ("GigabitEthernet0/0/3", "active"),  # and port 3 fell again
        ]
        assert pipe.stats.alerts_opened == 3
    finally:
        go_on.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await _drop_credential(fac)


@pytest.mark.parametrize("failures", [1, 2])
async def test_a_failing_trap_loses_neither_the_batch_nor_its_retransmission(
    fac: Factory, settings: Settings, failures: int
) -> None:
    node_id, pipe, _ = await _two_ports(fac, settings)
    try:
        record, left = pipe._link, [failures]

        async def fail(db: AsyncSession, d: Any, *args: Any, **kwargs: Any) -> None:
            if traps.interface_index(d) == 4 and left[0]:
                left[0] -= 1
                await db.execute(text("SELECT 1 / 0"))  # aborts the transaction, like a conflict
            await record(db, d, *args, **kwargs)

        pipe._link = fail  # type: ignore[method-assign]
        bad = dgram(ip=HOST, ifindex=4, inform=True)
        out = await pipe.process([dgram(ip=HOST, ifindex=3), bad, dgram(ip=HOST, ifindex=9)])
        saved = await _trap_events(fac, node_id)
        names = [name for name, _ in await _link_alarms(fac, node_id)]
        if failures == 1:  # retried: everything is there, once
            assert (saved, len(out.responses)) == (3, 1)
            assert "GigabitEthernet0/0/4" in names
            assert pipe.stats.alerts_opened == 3
            return
        assert (saved, len(out.responses)) == (2, 0)  # not stored: not acknowledged
        assert "GigabitEthernet0/0/4" not in names
        assert pipe.stats.alerts_opened == 2
        again = await pipe.process([replace(bad, at=time.time())])  # the device retransmits
        assert (await _trap_events(fac, node_id), len(again.responses)) == (3, 1)
        assert "GigabitEthernet0/0/4" in [name for name, _ in await _link_alarms(fac, node_id)]
    finally:
        await _drop_credential(fac)


async def test_a_fall_older_than_the_catalog_closes_by_link_up_only(
    fac: Factory, settings: Settings
) -> None:
    node_id, ids = await _setup(fac)
    pipe = TrapPipeline(fac, settings)
    run = Run(fac, settings)
    await _trap(fac, pipe, node_id, up=False)  # no interface in the catalog yet
    key = f"trap:{node_id}:link:1"
    alert = await _by_key(fac, key)
    await _port(fac, node_id, ids)  # the discovery
    await run.read(**{OPER: 1})
    assert (await _by_key(fac, key)).state == "active"  # a reading cannot prove which port
    said = (await _said(fac, alert.id)).now
    assert "el catálogo no sabía qué interfaz era el ifIndex 1" in said
    assert "La cierra un trap linkUp de ese ifIndex" in said
    await _trap(fac, pipe, node_id, up=False)  # a fall of the now known interface: its own
    assert await _link_alarms(fac, node_id) == [
        ("ifIndex 1", "active"),
        ("GigabitEthernet0/0/1", "active"),
    ]
    await _trap(fac, pipe, node_id, up=True)
    assert await _link_alarms(fac, node_id) == [
        ("ifIndex 1", "resolved"),
        ("GigabitEthernet0/0/1", "resolved"),
    ]
    closed = await _said(fac, alert.id)
    assert closed.state == "notified"
    assert closed.now.startswith("El equipo notificó que el enlace volvió")
    assert "No consta una lectura posterior del puerto que lo confirme" in closed.now
    assert "el catálogo no sabía qué interfaz era" in closed.now


# --- alerts opened before the criterion was kept (ADR-091 addendum) -----------------------------


async def _as_before(fac: Factory, alert_id: int) -> None:
    async with fac() as db:
        alert = await db.get(Alert, alert_id)
        assert alert is not None
        alert.detail = {k: v for k, v in alert.detail.items() if k != "holding"}
        await db.commit()


async def test_an_old_alarm_does_not_borrow_the_thresholds_of_another_rule(
    fac: Factory, settings: Settings
) -> None:
    twin = _own(-20, -19)  # another rule with the thresholds the alert saved
    twin.severity, twin.name = "critical", "otra"
    run, alert_id, _ = await _low_rx(fac, settings, _own(), twin)
    async with fac() as db:
        alert = await db.get(Alert, alert_id)
        assert alert is not None
        warning = (await db.scalars(select(AlertRule).where(AlertRule.severity == "warning"))).one()
        alert.severity, alert.rule_key = "warning", f"db:{warning.id}"
        alert.detail = {**alert.detail, "trigger": -20.0, "recover": -19.0}
        warning.trigger, warning.recover = -26, -25
        await db.commit()
    await _as_before(fac, alert_id)
    await run.read(**rx(-19.5))  # never past the -19 saved at opening
    assert await _reason(fac, alert_id) == closure.NO_CRITERION


@pytest.mark.parametrize("before", [[], [-32.0, -24.0]])
async def test_an_old_alarm_held_by_its_untouched_opening_rule_still_recovers(
    fac: Factory, settings: Settings, before: list[float]
) -> None:
    run, alert_id, _ = await _low_rx(fac, settings)
    for value in before:  # worse and back to the rule that opened it
        await run.read(**rx(value))
    await _as_before(fac, alert_id)
    await run.read(**rx(-18))
    assert await _reason(fac, alert_id) == closure.RECOVERED


async def test_an_old_alarm_that_moved_to_another_rule_claims_nothing(
    fac: Factory, settings: Settings
) -> None:
    node_id, ids = await _setup(fac)
    await _in_dbm(fac, ids)
    run = Run(fac, settings)
    await run.read(**rx(-32))  # opened by «lost»; it keeps only that rule's thresholds
    alert = (await _alerts(fac, node_id))["optic.rx_power:active"]
    await run.read(**rx(-24))  # now held by «low», whose thresholds of then were never saved
    await _as_before(fac, alert.id)
    await run.read(**rx(-18))
    assert await _reason(fac, alert.id) == closure.NO_CRITERION


async def test_an_old_state_alarm_recovers_by_its_state(fac: Factory, settings: Settings) -> None:
    node_id, _ = await _setup(fac)
    run = Run(fac, settings)
    await run.read(**{OPER: 2})
    alert = (await _alerts(fac, node_id))["if.oper_status:active"]
    await _as_before(fac, alert.id)
    await run.read(**{OPER: 1})
    assert await _reason(fac, alert.id) == closure.RECOVERED


# --- what is announced is what gets written (ADR-091 addendum) ----------------------------------


@pytest.mark.parametrize(("dbm", "confirmed"), [(-18.0, True), (-24.0, False)])
async def test_without_rules_the_screen_announces_the_closing_the_evaluator_writes(
    fac: Factory, settings: Settings, dbm: float, confirmed: bool
) -> None:
    run, alert_id, ids = await _low_rx(fac, settings)
    run.device.values[HOST] = values(**rx(dbm))
    await _poll(run.poller, fac)  # read, not evaluated yet
    async with fac() as db:
        for severity, op in (("warning", "lt"), ("critical", "lt"), ("warning", "gt")):
            db.add(
                AlertRule(
                    name="apagada", metric_key="optic.rx_power", scope_kind="item",
                    scope_id=ids["optic.rx_power"], op=op, severity=severity, enabled=False,
                )
            )  # fmt: skip
        await db.commit()
    said = await _said(fac, alert_id)
    await run.ev.run_once()
    written = await _reason(fac, alert_id)
    assert (written == closure.RECOVERED) is confirmed
    assert (said.state == "recovered") is confirmed
    assert ("como recuperación confirmada por sondeo" in said.now) is confirmed
    assert ("sin que conste una recuperación" in said.now) is not confirmed


@pytest.mark.parametrize("what", ["relaxed", "disabled"])
@pytest.mark.parametrize("old", [True, False])
async def test_an_old_critical_alarm_does_not_forget_the_rule_below_that_also_held_it(
    fac: Factory, settings: Settings, old: bool, what: str
) -> None:
    node_id, ids = await _setup(fac)
    await _in_dbm(fac, ids)
    critical = _own(-30, -28)
    critical.severity, critical.name = "critical", "RX perdida"
    async with fac() as db:
        for rule in (_own(-20, -19), critical):
            rule.scope_kind, rule.scope_id = "item", ids["optic.rx_power"]
            db.add(rule)
        await db.commit()
    run = Run(fac, settings)
    await run.read(**rx(-32))
    alert = (await _alerts(fac, node_id))["optic.rx_power:active"]
    if old:
        await _as_before(fac, alert.id)
    async with fac() as db:
        low = (await db.scalars(select(AlertRule).where(AlertRule.severity == "warning"))).one()
        if what == "relaxed":
            low.trigger, low.recover = -30, -29
        else:
            low.enabled = False
        await db.commit()
    await run.read(**rx(-27))  # past the critical limit, short of the -19 that also held it
    written = await _reason(fac, alert.id)
    if old:  # the limit of the rule below was never saved: nothing proves a recovery
        assert written == closure.NO_CRITERION
    else:
        assert written.startswith(closure.CONFIG), written


@pytest.mark.parametrize("disabled", [False, True])
async def test_an_old_alarm_without_a_criterion_announces_what_gets_written(
    fac: Factory, settings: Settings, disabled: bool
) -> None:
    node_id, ids = await _setup(fac)
    await _in_dbm(fac, ids)
    run = Run(fac, settings)
    await run.read(**rx(-32))
    alert = (await _alerts(fac, node_id))["optic.rx_power:active"]
    await run.read(**rx(-24))  # moved to another rule: no verifiable criterion
    await _as_before(fac, alert.id)
    run.device.values[HOST] = values(**rx(-18))
    await _poll(run.poller, fac)
    if disabled:
        async with fac() as db:
            for severity, op in (("warning", "lt"), ("critical", "lt"), ("warning", "gt")):
                db.add(
                    AlertRule(
                        name="apagada", metric_key="optic.rx_power", scope_kind="item",
                        scope_id=ids["optic.rx_power"], op=op, severity=severity, enabled=False,
                    )
                )  # fmt: skip
            await db.commit()
    shown = await _shown(fac, settings, alert.id)
    await run.ev.run_once()
    written = await _reason(fac, alert.id)
    for where in ("home", "chat"):
        assert f"«{written}»" in shown[where], (where, shown[where])
        assert "sin que conste una recuperación" in shown[where]
        assert "criterio anterior" not in shown[where]
        if not disabled:
            assert "La configuración cambió" not in shown[where]


@pytest.mark.parametrize(("answers", "old"), [(False, False), (True, False), (True, True)])
async def test_a_node_alarm_without_rules_announces_the_closing_the_evaluator_writes(
    fac: Factory, settings: Settings, answers: bool, old: bool
) -> None:
    node_id, _ = await _setup(fac)
    device = Refusing()
    device.kind = ErrorKind.TIMEOUT
    run = Run(fac, settings, device)
    await run.poll()
    await run.poll()
    alert = (await _alerts(fac, node_id))["status:active"]
    if old:
        await _as_before(fac, alert.id)
    if answers:
        device.kind = None
        device.values[HOST] = values()
        await _poll(run.poller, fac)  # answered, not evaluated yet
    async with fac() as db:
        db.add(
            AlertRule(
                name="apagada", metric_key="node.status", scope_kind="node", scope_id=node_id,
                op="not_healthy", severity="critical", enabled=False,
            )
        )  # fmt: skip
        await db.commit()
    shown = await _shown(fac, settings, alert.id)
    async with fac() as db:
        row = await db.get(Alert, alert.id)
        assert row is not None
        ctx = tools.Ctx(
            db, UserRole.ADMIN,
            {"alerting.view": UserRole.VIEWER, "core.inventory.view": UserRole.VIEWER},
            frozenset({"alerting", "ai"}), settings=settings,
        )  # fmt: skip
        found = await diagnosis.subject(ctx, row)
        answer = await diagnosis.diagnose(ctx, None, found, "¿sigue caído?", model=False)
        report = " ".join([answer.summary, *(c.text for c in answer.claims)])
    await run.ev.run_once()
    written = await _reason(fac, alert.id)
    assert (written == closure.RECOVERED) is (answers and not old)
    for where, said in (("home", shown["home"]), ("chat", shown["chat"]), ("diagnosis", report)):
        assert "Sigue sin" not in said, (where, said)
        if written == closure.RECOVERED:
            assert "como recuperación confirmada por sondeo" in said, (where, said)
        else:
            assert f"«{written}»" in said, (where, said)
            assert "sin que conste una recuperación" in said, (where, said)


@contextlib.asynccontextmanager
async def _link_rule(fac: Factory, **definition: Any) -> AsyncIterator[None]:
    """An operator rule on linkDown, removed afterwards."""
    async with fac() as db:
        rule = TrapRule(
            name="regla de enlace", severity="warning", enabled=True,
            trap_oid=traps.LINK_DOWN, definition=definition,
        )  # fmt: skip
        db.add(rule)
        await db.commit()
        rule_id = rule.id
    try:
        yield
    finally:
        async with fac() as db:
            await db.execute(delete(TrapRule).where(TrapRule.id == rule_id))
            await db.commit()


async def _port4_alarms(fac: Factory, node_id: int) -> list[str]:
    """The states of the linkDown alarms of port 4 (not those of an operator rule)."""
    async with fac() as db:
        rows = await db.scalars(
            select(Alert.state)
            .where(Alert.dedup_key.like(f"trap:{node_id}:link:4%"))
            .order_by(Alert.id)
        )
        return list(rows)


async def _rule_alarms(fac: Factory, node_id: int) -> int:
    async with fac() as db:
        rows = await db.scalars(
            select(Alert).where(Alert.node_id == node_id, Alert.rule_key.like("traprule:%"))
        )
        return len(list(rows))


def _failing(
    monkeypatch: pytest.MonkeyPatch, module: Any, name: str, times: int
) -> tuple[list[int], list[int]]:
    """Make ``module.name`` abort the transaction while failures are left. Returns the event ids
    it was called for and the failures left (one-element list, to change them)."""
    real, calls, left = getattr(module, name), [], [times]

    async def call(db: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs["event_id"] if "event_id" in kwargs else args[0].id)
        result = await real(db, *args, **kwargs)
        if left[0]:
            left[0] -= 1
            await db.execute(text("SELECT 1 / 0"))  # after its writes: they must not stay
        return result

    monkeypatch.setattr(module, name, call)
    return calls, left


@pytest.mark.parametrize("failing", ["rule", "loop"])
async def test_a_follow_up_that_fails_once_is_retried_and_leaves_nothing_double(
    fac: Factory, settings: Settings, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    node_id, pipe, _ = await _two_ports(fac, settings)
    try:
        async with _link_rule(fac):
            module, name = (trap_engine, "apply") if failing == "rule" else (loop_incidents, "feed")
            calls, _ = _failing(monkeypatch, module, name, 1)
            out = await pipe.process([dgram(ip=HOST, ifindex=4, inform=True)])
            assert (len(calls), len(out.responses)) == (2, 1)
            assert await _trap_events(fac, node_id) == 1
            assert await _rule_alarms(fac, node_id) == 1
            assert await _port4_alarms(fac, node_id) == ["active"]
            assert pipe.stats.alerts_opened == 2
    finally:
        await _drop_credential(fac)


@pytest.mark.parametrize("failing", ["rule", "loop"])
async def test_a_follow_up_that_keeps_failing_is_not_acknowledged_nor_forgotten(
    fac: Factory, settings: Settings, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    node_id, pipe, _ = await _two_ports(fac, settings)
    try:
        async with _link_rule(fac):
            module, name = (trap_engine, "apply") if failing == "rule" else (loop_incidents, "feed")
            calls, left = _failing(monkeypatch, module, name, 2)  # both attempts
            bad = dgram(ip=HOST, ifindex=4, inform=True)
            out = await pipe.process([bad])
            assert (len(calls), len(out.responses)) == (2, 0)
            assert await _trap_events(fac, node_id) == 1  # the trap and its linkDown are kept
            assert await _port4_alarms(fac, node_id) == ["active"]
            assert await _rule_alarms(fac, node_id) == (0 if failing == "rule" else 1)
            await pipe.process([dgram(ip=HOST, ifindex=4, up=True)])  # the link is back

            left[0] = 2
            before = len(calls)
            out = await pipe.process([replace(bad, at=time.time())])  # still failing
            assert (len(calls) - before, len(out.responses)) == (2, 0)
            out = await pipe.process([replace(bad, at=time.time())])
            assert len(out.responses) == 1
            assert calls[-1] == calls[1]  # the stored reception (calls[0] was rolled back)
            assert await _trap_events(fac, node_id) == 2  # the linkDown and the linkUp, once
            assert await _rule_alarms(fac, node_id) == 1
            # the retransmissions of the old fall did not open it again after the linkUp
            assert await _port4_alarms(fac, node_id) == ["resolved"]
            done = len(calls)
            out = await pipe.process([replace(bad, at=time.time())])  # the ack was lost
            assert (len(calls), len(out.responses)) == (done, 1)
            assert await _trap_events(fac, node_id) == 2
    finally:
        await _drop_credential(fac)


async def test_a_rule_applied_late_does_not_open_what_was_already_recovered(
    fac: Factory, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id, pipe, _ = await _two_ports(fac, settings)
    try:
        async with _link_rule(fac, recovery_oid=traps.LINK_UP):
            _failing(monkeypatch, trap_engine, "apply", 2)
            bad = dgram(ip=HOST, ifindex=4, inform=True)
            await pipe.process([bad])
            await pipe.process([dgram(ip=HOST, ifindex=4, up=True)])  # the recovery, applied
            out = await pipe.process([replace(bad, at=time.time())])
            assert len(out.responses) == 1
            assert await _rule_alarms(fac, node_id) == 0
    finally:
        await _drop_credential(fac)


# --- one failing write must not lose the pass (audit 2026-12-18) -------------------------------


async def test_a_failed_write_is_evaluated_again_and_the_rest_is_stored(
    fac: Factory, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id, _ = await _setup(fac)
    run = Run(fac, settings)
    await run.read(**rx(-24))
    real = service.open_alert
    broken = [True]

    async def fails_once(db: AsyncSession, **kwargs: Any) -> Alert | None:
        if broken and kwargs["rule_key"] and "rx_power" in kwargs["dedup_key"]:
            broken.pop()
            await db.execute(text("SELECT 1/0"))  # the statement aborts the transaction
        return await real(db, **kwargs)

    monkeypatch.setattr(service, "open_alert", fails_once)
    await run.read(**rx(-24))
    assert not broken
    assert list(await _alerts(fac, node_id)) == []
    run.clock.t += 1
    await run.ev.run_once()  # the same reading, not skipped as «already evaluated»
    assert list(await _alerts(fac, node_id)) == ["optic.rx_power:active"]
