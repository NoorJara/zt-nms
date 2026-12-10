# ruff: noqa: E501, PT018
"""Stage 1 (ADR-095): the diagnosis of a node by the usual management first and its SAFE line only when
that fails, the same executor for alarms and the chat. Against the simulated devices of the lab
(``zt-lab-console``, 172.31.10.120/.121): SSH answers on .121 but ping and SNMP do not; lines 2001-2004
sit behind addresses that answer nothing. Needs ``make lab-up``."""

import asyncio
import shutil
import subprocess
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import asyncssh
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration import cli_lab
from tests.integration.test_console_safe import LAB_HOST, _world
from ztnms.core import console as console_inv
from ztnms.core import diagnosis as store
from ztnms.core import ssh_hostkeys as hk
from ztnms.core.config import Settings
from ztnms.core.db import create_session_factory
from ztnms.core.models import Alert, ConsoleLine, ConsoleServer, Node, NodeDiagnosis
from ztnms.modules.alerting import service as alerting
from ztnms.modules.alerting.evaluator import Evaluator
from ztnms.modules.cli import diagnosis as executor
from ztnms.modules.cli import service

MGMT_SSH_IP = "172.31.10.121"  # answers SSH and Telnet; ignores ping; no SNMP
DOWN_IP = "172.31.10.104"  # nothing answers there


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            await cli_lab.clean(db)
            await db.execute(delete(ConsoleServer).where(ConsoleServer.name.like("tc-safe%")))
            await db.execute(delete(ConsoleLine))
            await db.execute(
                delete(Alert).where(Alert.dedup_key.like("node:%"), Alert.title.like("%tc-diag%"))
            )
            await db.commit()

    await clean()
    service.reset_limits()
    yield f
    await clean()


def _console_log() -> str:
    docker = shutil.which("docker") or "docker"
    cmd = [docker, "exec", "zt-lab-console", "sh", "-c", "cat /var/log/zt-lab-cli/console.log"]
    return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout  # noqa: S603


def _new_lines(before: str) -> list[str]:
    after = _console_log()
    return after[len(before) :].splitlines() if after.startswith(before) else after.splitlines()


async def _run(
    fac: async_sessionmaker[AsyncSession], settings: Settings, node_id: int, goal: str = "full"
) -> NodeDiagnosis:
    async with fac() as db:
        row = await store.create_adhoc(db, node_id, origin="api", goal=goal)
        rid = row.id
        await db.commit()
    await executor.run(fac, settings, rid)
    async with fac() as db:
        out = await db.get(NodeDiagnosis, rid)
        assert out is not None
        return out


def _by_route(row: NodeDiagnosis) -> dict[str, dict[str, Any]]:
    return {a["route"]: a for a in row.attempts}


async def _trust_ssh(db: AsyncSession, node: Node, host: str, port: int) -> None:
    key = await asyncssh.get_server_host_key(host, port)
    assert key is not None
    await hk.trust(
        db, node, port, key.get_fingerprint("sha256"), user_id=None, source="lab",
        key_type=key.algorithm.decode(), note="laboratorio",
    )  # fmt: skip


async def test_ping_fails_and_ssh_works_so_the_safe_line_is_never_opened(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(
            db,
            settings,
            "C4-11-WWW",
            2002,
            "ssh",
            trusted=True,
            ip=MGMT_SSH_IP,
            profile="huawei-vrp",
        )
        node.cli_method = "ssh"
        await _trust_ssh(db, node, MGMT_SSH_IP, 22)
        await db.commit()
        nid = node.id
    before = _console_log()
    row = await _run(fac, settings, nid)
    routes = _by_route(row)
    assert routes["icmp"]["outcome"] == "timeout"  # ping fails
    assert routes["snmp"]["outcome"] in ("timeout", "not_configured")
    assert routes["ssh"]["outcome"] == "ok"
    assert "safe" not in routes  # the line was not even attempted
    assert row.reached_by == "ssh" and row.node_state == "operational"
    assert row.checks["uptime"]["text"] == "1 day, 12 hours, 0 minute"
    assert row.checks["mgmt_interface"]["ifname"] == "GigabitEthernet0/0/1"
    assert row.checks["mgmt_interface"]["state"] == "up"
    assert "SSH en la IP de gestión" in (row.conclusion or "")
    assert _new_lines(before) == []  # not one line of the console server was touched


async def test_management_down_and_safe_available_proves_identity_then_reads(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(db, settings, "C1-24-XXX", 2001, "ssh", trusted=True, ip=DOWN_IP)
        await db.commit()
        nid = node.id
    before = _console_log()
    row = await _run(fac, settings, nid)
    routes = _by_route(row)
    assert routes["icmp"]["outcome"] == "timeout"
    assert routes["ssh"]["outcome"] == "not_configured"  # CLI on the management IP is disabled
    assert routes["safe"]["outcome"] == "ok"
    assert "línea 2001" in routes["safe"]["via"]
    assert row.reached_by == "safe" and row.node_state == "operational"
    assert row.checks["uptime"]["text"].startswith("1 day")
    assert row.checks["mgmt_interface"]["state"] == "up"
    assert "Solo se comprobó el equipo por la consola serie" in (row.conclusion or "")
    lines = _new_lines(before)
    assert [ln for ln in lines if ln.startswith("2001 ssh wake")]
    cmds = [ln for ln in lines if " cmd " in ln]
    assert [c.split(" cmd ")[1].split(" session=")[0] for c in cmds] == [
        "'screen-length 0 temporary'", "'display version'", "'display ip interface brief'", "'quit'",
    ]  # fmt: skip
    async with fac() as db:
        again = await db.get(Node, nid)
        assert again is not None
        seen = (again.attrs or {}).get("console_identity")
        assert seen and seen["line"] == 2001 and "C1-24-XXX" in seen["prompt"]


async def test_a_line_wired_to_another_device_records_the_disagreement_and_gets_no_command(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(
            db, settings, "C9-99-NNN", 2004, "ssh", trusted=True, ip="172.31.10.109"
        )
        await db.commit()
        nid = node.id
    before = _console_log()
    row = await _run(fac, settings, nid)
    safe = _by_route(row)["safe"]
    assert safe["outcome"] == "identity_mismatch"
    assert "C5-30-VVV" in safe["detail"]
    assert row.reached_by is None and row.node_state == "unknown"
    lines = _new_lines(before)
    assert [ln for ln in lines if ln.startswith("2004 ssh wake")]
    assert not [ln for ln in lines if " cmd " in ln]  # the simulator received no command at all
    assert not [ln for ln in lines if "logout" in ln]  # and no «quit» either
    assert "identidad incorrecta" in (row.conclusion or "")
    assert "la credencial SAFE del nodo sí llegó al login" in safe["detail"]


async def test_every_route_down_lists_the_attempts_and_leaves_the_state_unknown(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(
            db, settings, "C6-00-AAA", 2003, "ssh", trusted=True, ip="172.31.10.108"
        )
        await console_inv.assign(db, node, None, None)  # no console line
        await db.commit()
        nid = node.id
    row = await _run(fac, settings, nid)
    routes = _by_route(row)
    assert routes["icmp"]["outcome"] == "timeout"
    assert routes["safe"]["outcome"] == "no_console"
    assert row.reached_by is None and row.node_state == "unknown"
    assert "desconocido" in (row.conclusion or "")
    for word in ("ICMP", "SNMP", "consola SAFE"):
        assert word in (row.conclusion or "")


async def test_a_cli_timeout_on_the_management_ip_is_recorded_apart_from_the_safe_result(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(db, settings, "C1-24-XXX", 2001, "ssh", trusted=True, ip=DOWN_IP)
        node.cli_method = "ssh"
        await db.commit()
        nid = node.id
    settings = settings.model_copy(update={"cli_connect_timeout_s": 3.0})
    row = await _run(fac, settings, nid)
    routes = _by_route(row)
    assert routes["ssh"]["outcome"] in (
        "timeout",
        "unreachable",
    )  # the management IP does not answer
    assert routes["safe"]["outcome"] == "ok"  # the line then does
    assert row.reached_by == "safe"


# --- the alarm starts it, once per episode -------------------------------------------------------


async def _drive(
    fac: async_sessionmaker[AsyncSession], settings: Settings, alert_id: int
) -> NodeDiagnosis:
    """Whoever claims the queue (this test or the stack's own worker) runs it; wait until it is done."""
    for _ in range(120):
        async with fac() as db:
            row = await store.for_alert(db, alert_id)
            assert row is not None
            if row.status in ("done", "failed"):
                return row
            claimed = await store.claim_next(db)
            claimed_id = claimed.id if claimed is not None else None
            await db.commit()
        if claimed_id is not None:
            await executor.run(fac, settings, claimed_id)
        await asyncio.sleep(1)
    pytest.fail("the diagnosis never finished")


async def test_the_alarm_queues_one_diagnosis_per_episode_and_a_new_fall_has_its_own(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(db, settings, "C1-24-XXX", 2001, "ssh", trusted=True, ip=DOWN_IP)
        node.display_name = "tc-diag-C1-24-XXX"
        node.console_expected_name = "C1-24-XXX"  # the inventory name is not the prompt's here
        node.mon_status, node.mon_fail_count = "warning", 3
        node.mon_detail = "SNMP sin respuesta en consultas consecutivas"
        await db.commit()
        nid = node.id
    ev = Evaluator(fac)
    await ev.run_once()
    async with fac() as db:
        first = (
            await db.execute(select(Alert).where(Alert.node_id == nid, Alert.state != "resolved"))
        ).scalar_one()
        queued = await store.for_alert(db, first.id)
        assert queued is not None and queued.origin == "alarm"
        assert queued.trigger == "snmp"  # the detector was the SNMP query
        assert "SNMP" in (queued.trigger_detail or "")
    for _ in range(3):  # re-evaluations of the SAME alarm add nothing
        await ev.run_once()
    row = await _drive(fac, settings, first.id)
    assert row.reached_by == "safe" and row.node_state == "operational"
    async with fac() as db:
        count = (
            (await db.execute(select(NodeDiagnosis).where(NodeDiagnosis.alert_id == first.id)))
            .scalars()
            .all()
        )
        assert len(count) == 1
        events = (
            (
                await db.execute(
                    __import__("sqlalchemy").text(
                        "SELECT message FROM alert_event WHERE alert_id = :a AND kind = 'diagnosis'"
                    ),
                    {"a": first.id},
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1 and "consola" in events[0]  # attached to the alarm's timeline
        # the alarm is NOT closed by the diagnosis: it keeps its own recovery criterion
        still = await db.get(Alert, first.id)
        assert still is not None and still.state != "resolved"
        # recovery, then a new fall: a new alarm and its own diagnosis
        await alerting.resolve(db, still, by="test", reason="recuperada")
        n = await db.get(Node, nid)
        assert n is not None
        n.mon_status = "up"
        await db.commit()
        n.mon_status, n.mon_fail_count = "warning", 3
        await db.commit()
    await ev.run_once()
    async with fac() as db:
        second = (
            await db.execute(select(Alert).where(Alert.node_id == nid, Alert.state != "resolved"))
        ).scalar_one()
        assert second.id != first.id
    again = await _drive(fac, settings, second.id)
    assert again.id != row.id and again.alert_id == second.id
    assert datetime.now(UTC) >= (again.finished_at or datetime.now(UTC))
    _ = LAB_HOST
