# ruff: noqa: E501, F811, PT018
"""The SAFE access of a node (ADR-098): its own credential, one session per line, who asked.
Against zt-lab-console; SYNTHETIC data."""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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
from ztnms.core import diagnosis as store
from ztnms.core.audit import Actor
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.models import AuditLog, CliCredential, Node
from ztnms.modules.cli import console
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
    assert "credencial asignada a su acceso SAFE" in safe["detail"]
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
    async with fac() as holder, console.line_lock(holder, host, 7001, 5):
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
