"""Audit #1 (ADR-050), the screens: observe (pending), approve by typing the verified
fingerprint, the transition, the badges «CLI pendiente de verificar», the LLDP retry and the audit.
Admin only."""

import asyncio
import re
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


async def _seed(settings: Settings, port: int, *, name: str = "n1") -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = await _node(db, settings, port, name=name)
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
    assert "Confiar y continuar" in page
    assert device.fingerprint in page
    st = run(_state(settings, node))
    assert st["keys"] == {device.fingerprint: "pending"}
    assert device.attempts == []  # observing sends no credential
    key_id = run(_key_id(settings, node))
    # «Confiar y continuar» carries the fingerprint the screen showed (still the observed one)
    bad = web.post(
        f"/m/cli/nodes/{node}/hostkeys/{key_id}/approve",
        data={"csrf_token": token, "fingerprint": "SHA256:" + "A" * 43},
        follow_redirects=True,
    )
    assert "otra clave" in bad.text
    assert run(_state(settings, node))["keys"] == {device.fingerprint: "pending"}
    ok = web.post(
        f"/m/cli/nodes/{node}/hostkeys/{key_id}/approve",
        data={"csrf_token": token, "fingerprint": device.fingerprint},
        follow_redirects=True,
    )
    assert "Clave aceptada" in ok.text
    assert "clave aceptada" in ok.text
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
    for path in (
        f"/m/cli/nodes/{node}/hostkeys/observe",
        f"/m/cli/nodes/{node}/consent",
        "/m/cli/consents",
    ):
        assert web.post(path, data={"csrf_token": token}).status_code == 403
    assert web.get("/m/cli/hostkeys").status_code == 403
    # an operator can still see the state of the node, without the approve form
    page = web.get(f"/m/cli/nodes/{node}").text
    assert "CLI pendiente de verificar" in page
    assert "Leer la clave del equipo ahora" not in page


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


def test_bulk_import_of_fingerprints(web: TestClient, settings: Settings, device: Device) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    node = run(_seed(settings, device.port))
    csv_text = (
        f"ip_gestion,huella_sha256,puerto\n127.0.0.1,{device.fingerprint},{device.port}\n"
        f"198.18.9.99,{device.fingerprint}\n"
    )
    form = {"csrf_token": token, "source": "inventory"}
    prev = web.post("/m/cli/hostkeys/import/preview", data={**form, "text": csv_text})
    assert prev.status_code == 200
    assert "127.0.0.1" in prev.text
    assert device.fingerprint in prev.text  # node, management IP, port and fingerprint
    assert f">{device.port}<" in prev.text
    assert "sin nodo" in prev.text  # a row with no node is said, not hidden
    assert "Aplicar 1 filas" in prev.text
    assert run(_state(settings, node))["keys"] == {}  # the preview created nothing
    # a «verified» import needs the admin's declaration
    digest = _digest(prev.text)
    form = {**form, "digest": digest}
    refused = web.post("/m/cli/hostkeys/import/confirm", data={**form, "text": csv_text})
    assert refused.status_code == 400
    assert "Marque la declaración" in refused.text
    assert run(_state(settings, node))["keys"] == {}
    ok = web.post("/m/cli/hostkeys/import/confirm",
                  data={**form, "text": csv_text, "declare": "1"})  # fmt: skip
    assert "1</strong> claves verificadas" in ok.text
    st = run(_state(settings, node))
    assert st["keys"] == {device.fingerprint: "trusted"}
    assert st["lldp"] == "pending"  # LLDP retried for that node only
    assert "CLI pendiente de verificar" not in web.get(f"/inventory/nodes/{node}").text
    assert run(_import_audit(settings)) == {"source": "inventory", "declared_verified": True}


def test_a_direct_keyscan_capture_only_creates_pending_keys(
    web: TestClient, settings: Settings, device: Device
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    node = run(_seed(settings, device.port))
    text = f"127.0.0.1 ssh-ed25519 {_pub_b64(device)}\n"
    prev = web.post("/m/cli/hostkeys/import/preview",
                    data={"csrf_token": token, "source": "keyscan", "text": text})  # fmt: skip
    web.post("/m/cli/hostkeys/import/confirm",
             data={"csrf_token": token, "source": "keyscan", "text": text,
                   "digest": _digest(prev.text)})  # fmt: skip
    assert run(_state(settings, node))["keys"] == {device.fingerprint: "pending"}
    assert "CLI pendiente de verificar" in web.get(f"/inventory/nodes/{node}").text


def _digest(page: str) -> str:
    found = re.search(r'name="digest" value="([0-9a-f]{64})"', page)
    assert found, "the preview must carry the digest of what it shows"
    return found.group(1)


def test_a3_03_the_confirmation_refuses_what_changed_after_the_preview(
    web: TestClient, settings: Settings, device: Device
) -> None:
    """Another administrator verifies a different key between the preview and the confirmation:
    the replacement the first administrator never saw must not be applied."""
    token = login(web, make_user(settings, UserRole.ADMIN))
    node = run(_seed(settings, device.port))
    form = {"csrf_token": token, "source": "inventory", "declare": "1"}
    first = f"ip_gestion,huella_sha256,puerto\n127.0.0.1,{device.fingerprint},{device.port}\n"
    prev = web.post("/m/cli/hostkeys/import/preview", data={**form, "text": first})
    digest = _digest(prev.text)
    other = "SHA256:" + "B" * 43
    run(_trust(settings, node, device.port, other))  # the other administrator, meanwhile
    late = web.post(
        "/m/cli/hostkeys/import/confirm", data={**form, "text": first, "digest": digest}
    )
    assert late.status_code == 409
    assert "cambiaron desde la vista previa" in late.text
    assert "reemplaza la huella verificada actual" in late.text  # the new plan is shown
    assert run(_state(settings, node))["keys"] == {other: "trusted"}  # nothing was applied
    # no digest, or a forged one, never applies either
    for bad in ({}, {"digest": "0" * 64}):
        r = web.post("/m/cli/hostkeys/import/confirm", data={**form, "text": first, **bad})
        assert r.status_code == 409
    assert run(_state(settings, node))["keys"] == {other: "trusted"}
    # the operator reviews the new preview and confirms it: now it applies
    again = web.post("/m/cli/hostkeys/import/preview", data={**form, "text": first})
    ok = web.post("/m/cli/hostkeys/import/confirm",
                  data={**form, "text": first, "digest": _digest(again.text)})  # fmt: skip
    assert ok.status_code == 200
    keys = run(_state(settings, node))["keys"]
    assert keys[device.fingerprint] == "trusted"


def test_a3_03_a_change_after_the_check_aborts_the_whole_batch(
    web: TestClient, settings: Settings, device: Device
) -> None:
    """The other administrator verifies a key AFTER the digest matched and BEFORE apply() writes:
    the lock plus the re-check inside apply() must refuse, and nothing of the batch stays."""
    from ztnms.core import ssh_hostkey_import as imp

    node = run(_seed(settings, device.port))
    text = f"ip_gestion,huella_sha256,puerto\n127.0.0.1,{device.fingerprint},{device.port}\n"
    other = "SHA256:" + "B" * 43

    async def go() -> tuple[bool, dict[str, str]]:
        engine = create_engine(settings, pool_size=2)
        try:
            async with create_session_factory(engine)() as db:
                entries, _ = imp.parse(text)
                rows = await imp.match(db, entries)  # the plan: "ok", nothing verified yet
                assert [r.status for r in rows] == ["ok"]
                await _trust(settings, node, device.port, other)  # the other administrator
                stale = False
                try:
                    await imp.apply(db, rows, source="inventory", user_id=None)
                except imp.StaleImport:
                    stale = True
                await db.rollback()
            async with create_session_factory(engine)() as db:
                keys = (
                    await db.execute(select(SshHostKey).where(SshHostKey.node_id == node))
                ).scalars()
                return stale, {k.fingerprint: k.state for k in keys}
        finally:
            await engine.dispose()

    stale, keys = run(go())
    assert stale
    assert keys == {other: "trusted"}  # the key nobody reviewed was not revoked


def test_a3_03_a_malformed_digest_is_a_409_not_a_500(
    web: TestClient, settings: Settings, device: Device
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    run(_seed(settings, device.port))
    text = f"ip_gestion,huella_sha256,puerto\n127.0.0.1,{device.fingerprint},{device.port}\n"
    r = web.post("/m/cli/hostkeys/import/confirm",
                 data={"csrf_token": token, "source": "inventory", "declare": "1",
                       "text": text, "digest": "ñandú"})  # fmt: skip
    assert r.status_code == 409


async def _trust(settings: Settings, node_id: int, port: int, fingerprint: str) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = await db.get(Node, node_id)
            assert node is not None
            await hk.trust(db, node, port, fingerprint, user_id=None, source="import",
                           key_type="ssh-ed25519")  # fmt: skip
            await db.commit()
    finally:
        await engine.dispose()


def _pub_b64(device: Device) -> str:
    return str(device.key.convert_to_public().export_public_key("openssh").decode().split()[1])


async def _import_audit(settings: Settings) -> dict[str, object]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            row = (
                await db.execute(
                    select(AuditLog).where(AuditLog.action == "ssh_hostkey.import")
                    .order_by(AuditLog.id.desc()).limit(1)
                )
            ).scalar_one()  # fmt: skip
            after = dict(row.after or {})
            assert row.user_id is not None
            assert row.username  # who did it
            return {"source": after["source"], "declared_verified": after["declared_verified"]}
    finally:
        await engine.dispose()


SCOPE_SERVER = "scope-srv-web-test"


async def _drop_scope_server(settings: Settings) -> None:
    from sqlalchemy import delete

    from ztnms.core.models import ConsoleServer

    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(ConsoleServer).where(ConsoleServer.name == SCOPE_SERVER))
            await db.commit()
    finally:
        await engine.dispose()


async def _two_pending_same_port(settings: Settings, port: int) -> int:
    """One node, one port, a pending key of the device and a pending key of its console server."""
    from ztnms.core.models import ConsoleServer

    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = await _node(db, settings, port, name="n-scope")
            server = ConsoleServer(name=SCOPE_SERVER, host="198.18.97.9", method="ssh")
            db.add(server)
            await db.flush()
            node.console_server_id = server.id
            node.console_port = port
            for scope, letter in (("mgmt", "D"), ("console", "S")):
                db.add(
                    SshHostKey(
                        node_id=node.id,
                        scope=scope,
                        port=port,
                        fingerprint="SHA256:" + letter * 43,
                        state="pending",
                        source="observed",
                    )
                )
            await db.commit()
            return int(node.id)
    finally:
        await engine.dispose()


def test_the_approval_screen_tells_the_device_key_from_the_console_server_key(
    web: TestClient, settings: Settings, device: Device
) -> None:
    """Same node and port, a pending key of each scope: the administrator must be able to tell which
    belongs to the device and which to the console server before trusting either."""
    login(web, make_user(settings, UserRole.ADMIN))
    run(_drop_scope_server(settings))  # a leftover of an earlier failed run
    run(_two_pending_same_port(settings, device.port))
    try:
        page = web.get("/m/cli/hostkeys").text
    finally:
        run(_wipe(settings))
        run(_drop_scope_server(settings))

    def row(letter: str) -> str:
        start = page.index("SHA256:" + letter * 43)  # first in the row's checkbox
        return page[start : page.index("</tr>", start)]

    row_d, row_s = row("D"), row("S")
    assert "Equipo (SSH de gestión)" in row_d
    assert "Servidor de consola (línea SAFE)" in row_s
    assert "Servidor de consola (línea SAFE)" not in row_d
