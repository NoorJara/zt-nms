# ruff: noqa: E501, F811, PT018
"""The SAFE access of a node (ADR-098): its own credential, one session per line, who asked.
Against zt-lab-console; SYNTHETIC data."""

import asyncio

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration import cli_lab
from tests.integration.test_console_safe import CISCO, HUAWEI, _spec, _world, fac  # noqa: F401
from tests.integration.test_diagnosis import (
    MGMT_SSH_IP,
    _by_route,
    _console_log,
    _new_lines,
    _run,
    _trust_ssh,
)
from ztnms.core import cli_credentials as pool
from ztnms.core import console as console_inv
from ztnms.core import diagnosis as store
from ztnms.core.audit import Actor
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.models import AuditLog, CliCredential, ConsoleLine, Node, NodeDiagnosis
from ztnms.modules.cli import console, service
from ztnms.modules.cli import diagnosis as executor
from ztnms.modules.cli.access import encrypt_secret

IP = "172.31.10.104"


async def test_without_its_own_credential_no_line_is_opened(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    async with fac() as db:
        node = await _world(db, settings, HUAWEI, 7001, "ssh", trusted=True, ip=IP)
        node.console_credential_id = None  # the management chain is still there
        await db.commit()
        nid = node.id
    before = _console_log()
    row = await _run(fac, settings, nid)
    safe = _by_route(row)["safe"]
    assert safe["outcome"] == "not_configured"
    assert "Falta asignar credencial SAFE" in safe["detail"]
    assert _new_lines(before) == []
    async with fac() as db:
        refused = (
            await db.execute(select(AuditLog).where(AuditLog.action == "console.refused", AuditLog.object_id == str(nid)))
        ).scalars().all()  # fmt: skip
        assert refused


async def test_a_rejected_credential_ends_the_attempt_and_no_other_is_tried(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    async with fac() as db:
        node = await _world(db, settings, CISCO, 7002, "telnet", trusted=False, profile="cisco-iosxe", ip=IP)  # fmt: skip
        good = list((await pool.effective_chain(db, node.id, node.site_id))[0])
        wrong = CliCredential(name="tc-safe-wrong", username="ztlab", secret_enc=encrypt_secret(SecretBox(settings.secret_key), "not-the-password", None))  # fmt: skip
        db.add(wrong)
        await db.flush()
        node.console_credential_id = wrong.id
        await cli_lab.authorize(db, node)
        await db.commit()
        nid, wrong_id = node.id, wrong.id
    try:
        before = _console_log()
        async with fac() as db:
            node = await db.get(Node, nid)
            assert node is not None and good
            run = await console.run_keys(db, settings, node, _spec("cisco-iosxe"), ["cpu"])
            await db.commit()
        assert run.kind == "auth_rejected" and "tc-safe-wrong" in run.error
        lines = _new_lines(before)
        assert len([ln for ln in lines if " wake " in ln]) == 1  # one session
        assert not [ln for ln in lines if " login " in ln or " cmd " in ln]
    finally:
        async with fac() as db:
            await db.delete(await db.get(CliCredential, wrong_id))
            await db.commit()


async def test_two_requests_never_hold_the_line_at_once(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    async with fac() as db:
        node = await _world(db, settings, HUAWEI, 7001, "ssh", trusted=True, ip=IP)
        await db.commit()
        nid, host = node.id, (await db.get(console.ConsoleServer, node.console_server_id)).host  # type: ignore[union-attr,arg-type]
    before = _console_log()
    async with fac() as holder, console.line_lease(holder, host, 7001, 5):
        # somebody else (another process) holds the line: nothing is opened, and it says so
        wait, console.LINE_WAIT_S = console.LINE_WAIT_S, 0.5
        try:
            async with fac() as db:
                node = await db.get(Node, nid)
                assert node is not None
                run = await console.run_keys(db, settings, node, _spec("huawei-vrp"), ["cpu"])
        finally:
            console.LINE_WAIT_S = wait
        assert run.kind == "busy" and not run.credentials_sent
        assert _new_lines(before) == []

    async def one() -> str | None:
        async with fac() as db:
            row = await store.create_adhoc(db, nid, origin="api", goal="full")
            rid = row.id
            await db.commit()
        return (await executor.run(fac, settings, rid)).reached_by

    assert await asyncio.gather(one(), one()) == ["safe", "safe"]
    # the second line is woken only after the first logged out (not merely after «quit» was sent)
    order = [ln.split()[2] for ln in _new_lines(before) if ln.split()[2] in ("wake", "logout")]
    assert order == ["wake", "logout", "wake", "logout"]


async def test_the_management_ip_session_is_audited_with_who_asked(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    async with fac() as db:
        node = await _world(db, settings, "C4-11-WWW", 2002, "ssh", trusted=True, ip=MGMT_SSH_IP)
        node.cli_method = "ssh"
        await _trust_ssh(db, node, MGMT_SSH_IP, 22)
        row = await store.create_adhoc(db, node.id, origin="api", goal="full")
        nid, rid = node.id, row.id
        await db.commit()
    await executor.run(fac, settings, rid, actor=Actor(None, "tc-operador"))
    async with fac() as db:
        entry = (
            await db.execute(select(AuditLog).where(AuditLog.action == "cli.run", AuditLog.object_id == str(nid)).order_by(AuditLog.id.desc()).limit(1))
        ).scalar_one()  # fmt: skip
        assert entry.username == "tc-operador"


async def _reservation(db: AsyncSession) -> list[str]:
    return list((await db.execute(select(ConsoleLine.state))).scalars())


async def test_without_an_expected_name_nothing_is_connected(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[object] = []

    async def spy(*a: object, **k: object) -> None:
        opened.append(a)
        raise AssertionError("no connection may be opened")

    monkeypatch.setattr(console.TelnetTransport, "open", spy)
    async with fac() as db:
        node = await _world(db, settings, CISCO, 7002, "telnet", trusted=False, profile="cisco-iosxe", ip=IP)  # fmt: skip
        node.sys_name = node.display_name = None
        await db.commit()
        nid = node.id
    before = _console_log()
    row = await _run(fac, settings, nid)
    safe = _by_route(row)["safe"]
    assert safe["outcome"] == "not_configured"
    assert "Pendiente de verificación" in safe["detail"]
    assert not opened and _new_lines(before) == []


async def test_another_device_is_named_and_the_node_state_stays_unknown(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """ADR-102: the inventory name is the reference even when the sysName matches the line."""
    from ztnms.web.routes.inventory import _line_mismatch

    async with fac() as db:
        node = await _world(db, settings, CISCO, 7002, "telnet", trusted=False, profile="cisco-iosxe", ip=IP)  # fmt: skip
        node.display_name = "C9-24-ABC"
        await db.commit()
        nid = node.id
    before = _console_log()
    row = await _run(fac, settings, nid)
    safe = _by_route(row)["safe"]
    said = (
        f"La consola respondió como {CISCO}. Se esperaba C9-24-ABC. "
        "Revise la asignación o el cableado de la línea 7002"
    )
    assert safe["outcome"] == "identity_mismatch" and said in safe["detail"]
    assert said in row.conclusion and row.node_state == "unknown" and not row.checks
    found = safe["identity"]
    assert (found["expected"], found["observed"], found["port"]) == ("C9-24-ABC", CISCO, 7002)
    assert found["server"] == "tc-safe-telnet" and found["host"] and found["at"]
    lines = _new_lines(before)
    assert [ln for ln in lines if " login " in ln] and not [ln for ln in lines if " cmd " in ln]
    async with fac() as db:
        node = await db.get(Node, nid)
        assert node is not None
        server = await db.get(console.ConsoleServer, node.console_server_id)
        assert await _line_mismatch(db, node, server) == found


async def test_the_configured_name_is_what_the_prompt_must_say(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(db, settings, CISCO, 7002, "telnet", trusted=False, profile="cisco-iosxe", ip=IP)  # fmt: skip
        node.sys_name = f"{CISCO}.example.net"  # the prompt does not carry the domain
        await db.commit()
        run = await console.run_keys(db, settings, node, _spec("cisco-iosxe"), ["cpu"])
        assert run.kind == "identity" and not run.outputs
        await db.execute(delete(ConsoleLine))  # the wrong-device session had reserved the line
        await console_inv.set_expected_name(db, node, CISCO)
        await db.commit()
        run = await console.run_keys(db, settings, node, _spec("cisco-iosxe"), ["cpu"])
        await db.commit()
        assert run.ok, run.error
        assert await _reservation(db) == []  # a confirmed closing leaves the line free


async def test_a_wrong_device_gets_no_command_and_the_line_stays_reserved(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(db, settings, HUAWEI, 7002, "telnet", trusted=False, ip=IP)
        before = _console_log()
        first = await console.run_keys(db, settings, node, _spec("huawei-vrp"), ["cpu"])
        await db.commit()
        assert first.kind == "identity" and "reservada" in first.error
        assert not [ln for ln in _new_lines(before) if " cmd " in ln]
        assert await _reservation(db) == ["unconfirmed"]
        again = _console_log()
        second = await console.run_keys(db, settings, node, _spec("huawei-vrp"), ["cpu"])
        assert second.kind == "busy" and "no confirmó su cierre" in second.error
        assert _new_lines(again) == []


async def test_a_closing_that_never_shows_keeps_the_line_reserved(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(console, "LINE_SETTLE_S", 0.0)
    async with fac() as db:
        node = await _world(db, settings, CISCO, 7002, "telnet", trusted=False, profile="cisco-iosxe", ip=IP)  # fmt: skip
        run = await console.run_keys(db, settings, node, _spec("cisco-iosxe"), ["cpu"])
        await db.commit()
        assert run.ok  # the reading happened; only the closing is unknown
        assert await _reservation(db) == ["unconfirmed"]
        second = await console.run_keys(db, settings, node, _spec("cisco-iosxe"), ["cpu"])
        assert second.kind == "busy"


@pytest.mark.parametrize("confirmed", [True, False])
async def test_a_cancelled_diagnosis_closes_its_session_and_releases_what_it_held(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    confirmed: bool,
) -> None:
    """Cancelled in the middle of a command, with a far end that is slow to close (or never shows
    it did): the transport is closed, no slot is kept and the line is free only if it showed so."""
    running, closed = asyncio.Event(), []
    real_close = console.CliSession.close

    async def slow_run(self: console.CliSession, key: str, params: object = None) -> str:
        running.set()
        await asyncio.sleep(60)
        return ""

    async def slow_close(self: console.CliSession, settle_s: float = 0.0) -> bool:
        await asyncio.sleep(1.0)  # the far end takes its time
        ended = await real_close(self, settle_s)
        closed.append(ended)
        return ended and confirmed

    monkeypatch.setattr(console.CliSession, "run", slow_run)
    monkeypatch.setattr(console.CliSession, "close", slow_close)
    async with fac() as db:
        node = await _world(db, settings, CISCO, 7002, "telnet", trusted=False, profile="cisco-iosxe", ip=IP)  # fmt: skip
        row = await store.create_adhoc(db, node.id, origin="api", goal="full")
        nid, rid = node.id, row.id
        await db.commit()
    task = asyncio.create_task(executor.run(fac, settings, rid))
    await asyncio.wait_for(running.wait(), 60)
    task.cancel()
    await asyncio.sleep(0.3)
    task.cancel()  # insisting does not skip the closing
    async with fac() as db:
        assert await _reservation(db) == ["active"]  # still held while it closes
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed == [True]  # «quit» went out and the line showed the end
    async with fac() as db:
        assert await _reservation(db) == ([] if confirmed else ["unconfirmed"])
        row = await db.get(NodeDiagnosis, rid)
        assert row is not None and row.status == "failed" and "cancelado" in row.conclusion
        entry = (
            await db.execute(select(AuditLog).where(AuditLog.action == "console.read", AuditLog.object_id == str(nid)))
        ).scalars().all()  # fmt: skip
        assert [e.after["kind"] for e in entry] == ["cancelled"]  # type: ignore[index]
    async with service.session_slots(nid, settings, 0.5):  # the node's slot is free again
        pass
