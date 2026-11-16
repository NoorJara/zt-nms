"""Audit #1 (ADR-050), the screens: observe (pending), approve by typing the verified
fingerprint, the transition, the badges «CLI pendiente de verificar», the LLDP retry and the audit.
Admin only."""

import asyncio
import threading
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration import cli_lab
from tests.integration.test_ssh_hostkeys import Device, _node
from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import ssh_hostkeys as hk
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Alert, AuditLog, Event, Node, NodeStage, SshHostKey
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.cli import service

MODULES = load_modules(["about", "snmp", "discovery", "cli", "topology"])


@pytest.fixture
async def adevice() -> AsyncIterator[Device]:
    d = Device()
    await d.start()
    yield d
    await d.stop()


@pytest.fixture
def device() -> Iterator[Device]:
    """The SSH server in its OWN thread and loop: these tests are synchronous (a TestClient blocks
    the test's loop, so a server living in it would never answer)."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    d = Device()
    asyncio.run_coroutine_threadsafe(d.start(), loop).result(10)
    yield d
    asyncio.run_coroutine_threadsafe(d.stop(), loop).result(10)
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            from sqlalchemy import delete

            await cli_lab.clean(db)
            await db.execute(delete(Alert).where(Alert.dedup_key.like("ssh-hostkey:%")))
            await db.execute(delete(Event).where(Event.kind.like("ssh_key_%")))
            await hk.disable_transition(db)
            await db.commit()
    finally:
        await engine.dispose()


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    run(_wipe(settings))
    cleanup(settings)
    service.reset_limits()
    with client_for(settings, MODULES) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


async def _seed(settings: Settings, port: int) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = await _node(db, settings, port)
            why = f"{hk.IDENTITY_PENDING}: la identidad SSH del equipo no está verificada"
            db.add(NodeStage(node_id=node.id, stage="lldp", status="skipped", reason=why))
            await db.commit()
            return int(node.id)
    finally:
        await engine.dispose()


async def _state(settings: Settings, node_id: int) -> dict[str, object]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            keys = list(
                (
                    await db.execute(select(SshHostKey).where(SshHostKey.node_id == node_id))
                ).scalars()
            )
            lldp = await db.get(NodeStage, (node_id, "lldp"))
            audit = list(
                (
                    await db.execute(select(AuditLog).where(AuditLog.action.like("%ssh_key%")))
                ).scalars()
            )
            return {
                "keys": {k.fingerprint: k.state for k in keys},
                "lldp": lldp.status if lldp else None,
                "audit": [(a.action, str(a.after), str(a.summary)) for a in audit],
            }
    finally:
        await engine.dispose()


def test_observe_approve_and_retry_lldp(
    web: TestClient, settings: Settings, device: Device
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    node = run(_seed(settings, device.port))
    page = web.get(f"/m/cli/nodes/{node}").text
    assert "CLI pendiente de verificar" in page  # SSH node, nothing observed yet
    assert "Todavía no hay claves registradas" in page
    # a direct capture enters as PENDING, never as trusted
    r = web.post(f"/m/cli/nodes/{node}/hostkeys/observe", data={"csrf_token": token})
    assert r.status_code == 303
    page = web.get(f"/m/cli/nodes/{node}").text
    assert "pendiente de verificación" in page
    assert device.fingerprint in page
    st = run(_state(settings, node))
    assert st["keys"] == {device.fingerprint: "pending"}
    assert device.attempts == []  # observing sends no credential
    key_id = run(_key_id(settings, node))
    # the fingerprint must be typed, and must be the observed one
    bad = web.post(
        f"/m/cli/nodes/{node}/hostkeys/{key_id}/approve",
        data={"csrf_token": token, "fingerprint": "SHA256:" + "A" * 43},
        follow_redirects=True,
    )
    assert "no coincide" in bad.text
    assert run(_state(settings, node))["keys"] == {device.fingerprint: "pending"}
    ok = web.post(
        f"/m/cli/nodes/{node}/hostkeys/{key_id}/approve",
        data={"csrf_token": token, "fingerprint": device.fingerprint},
        follow_redirects=True,
    )
    assert "Clave verificada y aprobada" in ok.text
    assert "identidad verificada" in ok.text
    st = run(_state(settings, node))
    assert st["keys"] == {device.fingerprint: "trusted"}
    assert st["lldp"] == "pending"  # LLDP queued again, nothing else of the node
    actions = [a for a, _after, _s in st["audit"]]  # type: ignore[attr-defined]
    assert "node.ssh_key_observe" in actions
    assert "node.ssh_key_approve" in actions
    assert "pw0" not in str(st["audit"])  # never a secret in the audit
    assert "CLI pendiente de verificar" not in web.get(f"/inventory/nodes/{node}").text


async def _key_id(settings: Settings, node_id: int) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (
                    await db.execute(select(SshHostKey.id).where(SshHostKey.node_id == node_id))
                ).scalar_one()
            )
    finally:
        await engine.dispose()


def test_only_an_admin_can_approve_or_observe(
    web: TestClient, settings: Settings, device: Device
) -> None:
    node = run(_seed(settings, device.port))
    token = login(web, make_user(settings, UserRole.OPERATOR))
    for path in (f"/m/cli/nodes/{node}/hostkeys/observe", "/m/cli/hostkeys/transition"):
        assert web.post(path, data={"csrf_token": token}).status_code == 403
    assert web.get("/m/cli/hostkeys").status_code == 403
    # an operator can still see the state of the node, without the approve form
    page = web.get(f"/m/cli/nodes/{node}").text
    assert "CLI pendiente de verificar" in page
    assert "Observar la clave ahora" not in page


def test_the_transition_page_and_the_notice_in_the_node_list(
    web: TestClient, settings: Settings, device: Device
) -> None:
    from datetime import UTC, datetime, timedelta

    token = login(web, make_user(settings, UserRole.ADMIN))
    run(_seed(settings, device.port))
    before = run(_transition_audits(settings))
    page = web.get("/m/cli/hostkeys").text
    assert "Sin transición" in page
    until = (datetime.now(UTC) + timedelta(days=30)).date().isoformat()
    bad = web.post("/m/cli/hostkeys/transition",
                   data={"csrf_token": token, "action": "enable", "until": "2020-01-01"},
                   follow_redirects=True)  # fmt: skip
    assert "ya pasó" in bad.text
    web.post("/m/cli/hostkeys/transition",
             data={"csrf_token": token, "action": "enable", "until": until})  # fmt: skip
    assert f"Transición activa hasta el {until}" in web.get("/m/cli/hostkeys").text
    nodes = web.get("/inventory/nodes").text
    assert f"Transición de claves SSH hasta el {until}" in nodes
    assert "CLI pendiente de verificar" in nodes  # the badge is separate from the SNMP status
    web.post("/m/cli/hostkeys/transition", data={"csrf_token": token, "action": "end"})
    assert "Transición de claves SSH" not in web.get("/inventory/nodes").text
    # enabling and ending are audited (the rejected attempt changed nothing: it is not)
    assert run(_transition_audits(settings)) - before == 2


async def _transition_audits(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = (
                await db.execute(
                    select(AuditLog).where(AuditLog.action == "ssh_hostkey.transition")
                )
            ).scalars()
            return len(list(rows))
    finally:
        await engine.dispose()


async def test_the_batch_counter_counts_nodes_waiting_for_identity(
    engine: AsyncEngine, settings: Settings, adevice: Device
) -> None:
    device = adevice
    from ztnms.modules.discovery.routes import _batch_ssh

    fac: async_sessionmaker[AsyncSession] = create_session_factory(engine)
    async with fac() as db:
        await cli_lab.clean(db)
    try:
        async with fac() as db:
            node = await _node(db, settings, device.port)
            node.attrs = {**(node.attrs or {}), "import_batch": "batch-hk-test"}
            await db.commit()
        async with fac() as db:
            assert await _batch_ssh(db, "batch-hk-test") == {
                "pending": 1,
                "changed": 0,
                "verified": 0,
            }
        async with fac() as db:
            n = await db.get(Node, node.id)
            assert n is not None
            await hk.trust(
                db,
                n,
                device.port,
                device.fingerprint,
                user_id=None,
                source="import",
                key_type="ssh-ed25519",
            )
            await db.commit()
        async with fac() as db:
            assert await _batch_ssh(db, "batch-hk-test") == {
                "pending": 0,
                "changed": 0,
                "verified": 1,
            }
    finally:
        async with fac() as db:
            await cli_lab.clean(db)
