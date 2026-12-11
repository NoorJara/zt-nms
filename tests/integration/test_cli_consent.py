# ruff: noqa: PT018
"""No credential over Telnet or a SAFE line without an admin's authorization (ADR-111)."""

import ast
import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

import asyncssh
import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration import cli_lab
from tests.integration.test_cli_reach import (
    MODULES,
    _chip,
    _lab_clean,
    _lab_node_ids,
    _set,
    settings_clean,  # noqa: F401
)
from tests.integration.test_console_safe import CISCO, _spec, _world, fac  # noqa: F401
from tests.integration.test_diagnosis import _console_log, _new_lines
from tests.integration.test_ssh_hostkeys import (  # noqa: F401
    SPEC,
    Device,
    _node,
    device,
)
from tests.integration.test_ssh_hostkeys import fac as hk_fac  # noqa: F401
from tests.integration.webtools import client_for, login, make_user, run
from ztnms.core import bulk_lock, deletion, node_sites
from ztnms.core import cli_credentials as pool
from ztnms.core import console as console_inv
from ztnms.core import ssh_hostkeys as hk
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    AppSetting,
    AuditLog,
    CliCredential,
    ConsoleServer,
    Node,
    NodeCliConsent,
    Site,
    SshHostKey,
)
from ztnms.core.roles import UserRole
from ztnms.modules.cli import access, consent, console, gate, service
from ztnms.modules.cli.access import ClearTextNotAuthorizedError, encrypt_secret
from ztnms.modules.cli.errors import CliAuthError, CliWithdrawnError
from ztnms.modules.cli.transport import SshTransport, TelnetTransport
from ztnms.modules.discovery.service import catalog


async def test_telnet_sends_nothing_until_it_is_authorized(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings, method="telnet")
    spec = catalog().get("huawei-vrp").cli  # type: ignore[union-attr]
    assert spec is not None
    async with fac() as db:
        node = await db.get(Node, ids["zt-atn-sim"])
        assert node is not None
        assert await consent.revoke(db, node.id, consent.TELNET)
        await db.commit()
        with pytest.raises(ClearTextNotAuthorizedError, match="Telnet no está autorizado"):
            await service.run_commands(db, settings, node, spec, ["version"], use="console")
        await db.rollback()
        node = await db.get(Node, ids["zt-atn-sim"])
        assert node is not None
        await cli_lab.authorize(db, node)
        await db.commit()
        results = await service.run_commands(db, settings, node, spec, ["version"], use="console")
        assert results[0].ok, results[0].error
        await db.commit()
        # an authorization covers one destination: another port, or the way back, voids it
        for port in (2323, None):
            node.cli_port = port
            await db.commit()
            with pytest.raises(ClearTextNotAuthorizedError):
                await service.run_commands(db, settings, node, spec, ["version"], use="console")
            await db.rollback()
            node = await db.get(Node, ids["zt-atn-sim"])
            assert node is not None


async def test_a_console_line_gets_the_credential_only_after_confirmation(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    async with fac() as db:
        node = await _world(
            db, settings, CISCO, 7002, "telnet", trusted=False, profile="cisco-iosxe"
        )
        nid = node.id

    async def read() -> console.ConsoleRun:
        async with fac() as db:
            node = await db.get(Node, nid)
            assert node is not None
            result = await console.run_keys(db, settings, node, _spec("cisco-iosxe"), ["cpu"])
            await db.commit()
            return result

    async def authorize() -> None:
        async with fac() as db:
            node = await db.get(Node, nid)
            assert node is not None
            await cli_lab.authorize(db, node)
            await db.commit()

    assert (await read()).ok
    # moving the line, or changing the console server's address, voids the confirmation
    for change in ("line", "server"):
        async with fac() as db:
            node = await db.get(Node, nid)
            assert node is not None
            server = await db.get(ConsoleServer, node.console_server_id)
            assert server is not None
            if change == "line":
                original, node.console_port = node.console_port, 7099
                await db.flush()
                node.console_port = original
            else:
                address, server.host = server.host, "198.18.0.99"
                await db.flush()
                server.host = address
            await db.commit()
        before = _console_log()
        with pytest.raises(console.ConsoleNotConfiguredError, match="no está confirmada"):
            await read()
        assert _new_lines(before) == []  # the line was not even opened
        await authorize()
        assert (await read()).ok


def test_only_an_admin_authorizes_what_was_on_screen(settings_clean: Settings) -> None:  # noqa: F811
    settings = settings_clean
    ids = run(_lab_node_ids(settings))
    node = ids["zt-atn-sim"]
    operator = make_user(settings, UserRole.OPERATOR, tag="consent-op")
    admin = make_user(settings, UserRole.ADMIN, tag="consent-adm")
    run(_set(settings, node, cli_method="telnet", cli_port=2323))
    try:
        with client_for(settings, MODULES) as client:
            csrf = login(client, operator)
            url = f"/m/cli/nodes/{node}/consent"
            page = client.get(f"/m/cli/nodes/{node}").text
            assert "Telnet: falta autorizar" in page and 'name="token"' not in page
            assert client.post(url, data={"csrf_token": csrf, "kind": "telnet"}).status_code == 403
            assert _chip(client.get("/m/cli/").text, node) == "Autorizar Telnet"
        with client_for(settings, MODULES) as client:
            csrf = login(client, admin)
            listed = client.get("/m/cli/hostkeys").text
            value = _item(listed, node)
            stale = client.post(url, data={"csrf_token": csrf, "kind": "telnet", "token": "x"})
            assert stale.status_code == 409 and "La configuración cambió" in stale.text
            done = client.post(
                "/m/cli/consents",
                data={"csrf_token": csrf, "item": value},
                follow_redirects=True,
            )
            assert "1 autorizados" in done.text
            page = client.get(f"/m/cli/nodes/{node}").text
            assert "Telnet autorizado por" in page and admin[0] in page
            client.post(url, data={"csrf_token": csrf, "kind": "telnet", "action": "revoke"})
            assert "Telnet: falta autorizar" in client.get(f"/m/cli/nodes/{node}").text
        assert run(_audits(settings, node)) == ["cli.consent_grant", "cli.consent_revoke"]
    finally:
        run(_lab_clean(settings))


def _item(html: str, node_id: int) -> str:
    marker = f'name="item" value="{node_id}:telnet:'
    start = html.index(marker) + len('name="item" value="')
    return html[start : html.index('"', start)]


async def _audits(settings: Settings, node_id: int) -> list[str]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(AuditLog.action)
                .where(AuditLog.object_id == str(node_id), AuditLog.action.like("cli.consent%"))
                .order_by(AuditLog.id)
            )
            return list(rows.scalars())
    finally:
        await engine.dispose()


# --- review of ca0d3c2 ----------------------------------------------------------------


async def _telnet_node(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> tuple[int, int]:
    """A lab Telnet node that INHERITS method and port from its site, with its authorization."""
    ids = await cli_lab.lab_nodes(fac, settings, method="telnet")
    nid = ids["zt-atn-sim"]
    async with fac() as db:
        node = await db.get(Node, nid)
        assert node is not None
        site = await db.get(Site, node.site_id)
        assert site is not None
        node.cli_method, site.cli_method = None, "telnet"
        await db.flush()
        await cli_lab.authorize(db, node)
        await db.commit()
        return nid, site.id


async def _is_granted(db: AsyncSession, node_id: int) -> bool:
    node = await db.get(Node, node_id, populate_existing=True)
    assert node is not None
    binding = await consent.current_binding(db, node, consent.TELNET)
    return binding is not None and bool(await consent.granted(db, node_id, consent.TELNET, binding))


@pytest.mark.parametrize(
    "change",
    ["node_ip", "site_port", "site_method", "default_port", "node_chain", "default_chain"],
)
async def test_a_change_voids_the_authorization_even_if_it_is_undone(
    change: str,
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, site_id = await _telnet_node(fac, settings)
    async with fac() as db:
        node = await db.get(Node, nid)
        site = await db.get(Site, site_id)
        assert node is not None and site is not None
        own = await pool.chain(db, "node", nid)
        other = CliCredential(name=f"{cli_lab.SITE}-other", username="x", secret_enc=b"x")
        db.add(other)
        await db.flush()
        if change == "default_chain":
            before = await pool.chain(db, "default")
            await pool.set_chain(db, "node", nid, [])
            await pool.set_chain(db, "default", 0, own)
            await db.flush()
            await cli_lab.authorize(db, node)
        await db.commit()
        assert await _is_granted(db, nid)
        # saving the same list again is not a change
        await pool.set_chain(db, "node", nid, await pool.chain(db, "node", nid))
        await db.commit()
        assert await _is_granted(db, nid)
        if change == "node_ip":
            old, node.mgmt_ip = node.mgmt_ip, "198.18.250.9"
            await db.flush()
            node.mgmt_ip = old
        elif change == "site_port":
            site.cli_port = 2323
            await db.flush()
            site.cli_port = None
        elif change == "site_method":
            site.cli_method = "ssh"
            await db.flush()
            site.cli_method = "telnet"
        elif change == "default_port":
            db.add(AppSetting(key="cli.default_port_telnet", value=2323))
            await db.flush()
            row = await db.get(AppSetting, "cli.default_port_telnet")
            await db.delete(row)
        elif change == "node_chain":
            await pool.set_chain(db, "node", nid, [other.id])
            await pool.set_chain(db, "node", nid, own)
        else:
            await pool.set_chain(db, "default", 0, [other.id])
            await pool.set_chain(db, "default", 0, own)
        await db.commit()
        assert not await _is_granted(db, nid)
        if change == "default_chain":
            await pool.set_chain(db, "default", 0, before)
            await db.commit()


async def test_a_change_after_the_screen_was_read_wins(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, site_id = await _telnet_node(fac, settings)
    async with fac() as db:
        node = await db.get(Node, nid)
        assert node is not None
        assert await consent.revoke(db, nid, consent.TELNET)
        await db.commit()
        seen = await consent.revision(db, nid, consent.TELNET)
        binding = await consent.current_binding(db, node, consent.TELNET)
        assert binding is not None
        async with fac() as other:  # someone changes the site and puts it back meanwhile
            site = await other.get(Site, site_id)
            assert site is not None
            site.cli_port = 2323
            await other.flush()
            site.cli_port = None
            await other.commit()
        assert not await consent.grant(db, nid, consent.TELNET, binding, None, "adm", seen=seen)
        assert not await _is_granted(db, nid)


@pytest.mark.parametrize("change", ["revoke", "address", "password"])
async def test_a_telnet_session_that_was_waiting_does_not_send_the_password(
    change: str,
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, _ = await _telnet_node(fac, settings)
    spec = catalog().get("huawei-vrp").cli  # type: ignore[union-attr]
    assert spec is not None
    async with fac() as db:
        node = await db.get(Node, nid)
        assert node is not None
        prep = await service.prepare(db, settings, node, spec, ["version"], use="console")
        await db.commit()
        # ... the session waits for its turn, and meanwhile:
        if change == "revoke":
            assert await consent.revoke(db, nid, consent.TELNET)
        elif change == "address":
            node.mgmt_ip = "198.18.250.9"
        else:
            cred = await db.get(CliCredential, prep.accesses[0].credential_id)
            assert cred is not None
            cred.secret_enc = encrypt_secret(SecretBox(settings.secret_key), "rotated", None)
        await db.commit()
    results, _access = await service.execute(prep, settings)
    assert results[0].kind == "withdrawn" and "no se envió la contraseña" in results[0].error


@pytest.mark.parametrize("change", ["untrust", "password"])
async def test_an_ssh_session_that_was_waiting_does_not_authenticate(
    change: str,
    hk_fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
    device: Device,  # noqa: F811
) -> None:
    async with hk_fac() as db:
        node = await _node(db, settings, device.port, creds=1)
        await hk.trust(
            db, node, device.port, device.fingerprint, user_id=None, source="lab",
            key_type="ssh-ed25519",
        )  # fmt: skip
        await db.commit()
        assert SPEC is not None
        prep = await service.prepare(db, settings, node, SPEC, ["version"], use="console")
        await db.commit()
        if change == "untrust":
            await db.execute(delete(SshHostKey).where(SshHostKey.node_id == node.id))
        else:
            cred = await db.get(CliCredential, prep.accesses[0].credential_id)
            assert cred is not None
            cred.secret_enc = encrypt_secret(SecretBox(settings.secret_key), "rotated", None)
        await db.commit()
    results, _access = await service.execute(prep, settings)
    assert results[0].kind == "withdrawn", results[0].error
    assert device.attempts == []  # the server never received a password


async def test_a_console_session_waiting_for_the_line_does_not_send_the_password(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    async with fac() as db:
        node = await _world(
            db, settings, CISCO, 7002, "telnet", trusted=False, profile="cisco-iosxe"
        )
        server = await db.get(ConsoleServer, node.console_server_id)
        assert server is not None
        nid, host = node.id, server.host

    async def read() -> console.ConsoleRun:
        async with fac() as db:
            node = await db.get(Node, nid)
            assert node is not None
            result = await console.run_keys(db, settings, node, _spec("cisco-iosxe"), ["cpu"])
            await db.commit()
            return result

    async with fac() as holder, console.line_lease(holder, host, 7002, 5):  # the line is busy
        waiting = asyncio.create_task(read())
        await asyncio.sleep(1)
        async with fac() as db:
            assert await consent.revoke(db, nid, consent.SAFE)
            await db.commit()
    run_ = await waiting
    assert run_.kind == "withdrawn" and not run_.credentials_sent


def test_the_batch_list_only_authorizes_its_own_nodes(
    settings_clean: Settings,  # noqa: F811
) -> None:
    settings = settings_clean
    ids = run(_lab_node_ids(settings))
    inside, outside = ids["zt-atn-sim"], ids["zt-xr-sim"]
    for node in (inside, outside):
        run(_set(settings, node, cli_port=2323))  # another destination: pending again
    admin = make_user(settings, UserRole.ADMIN, tag="consent-batch")
    try:
        with client_for(settings, MODULES) as client:
            csrf = login(client, admin)
            foreign = _item(client.get(f"/m/cli/hostkeys?ids={outside}").text, outside)
            scoped = client.get(f"/m/cli/hostkeys?ids={inside}").text
            assert f'value="{inside}:telnet:' in scoped
            assert f'value="{outside}:telnet:' not in scoped
            assert "con «" in scoped  # which credential would be sent
            refused = client.post(
                "/m/cli/consents",
                data={"csrf_token": csrf, "ids": str(inside), "item": foreign},
            )
            assert refused.status_code == 400
    finally:
        run(_lab_clean(settings))


# --- review of 66ae9fe ----------------------------------------------------------------


@pytest.mark.parametrize("change", ["revoke", "password", "address"])
async def test_nothing_that_allows_the_send_can_change_while_the_password_is_written(
    change: str,
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, _ = await _telnet_node(fac, settings)
    spec = catalog().get("huawei-vrp").cli  # type: ignore[union-attr]
    assert spec is not None
    async with fac() as db:
        node = await db.get(Node, nid)
        assert node is not None
        prep = await service.prepare(db, settings, node, spec, ["version"], use="console")
        await db.commit()

    async def writer() -> None:
        async with fac() as db:
            if change == "revoke":
                await consent.revoke(db, nid, consent.TELNET)
            elif change == "password":
                cred = await db.get(CliCredential, prep.accesses[0].credential_id)
                assert cred is not None
                cred.secret_enc = encrypt_secret(SecretBox(settings.secret_key), "new", None)
            else:
                node = await db.get(Node, nid)
                assert node is not None
                node.mgmt_ip = "198.18.250.9"
            await db.commit()

    async with service._still_allowed(fac, settings, nid, prep.host, prep.accesses[0], None):
        changing = asyncio.create_task(writer())
        done, _pending = await asyncio.wait({changing}, timeout=1.0)
        assert not done  # the change waits until the password has left
    await asyncio.wait_for(changing, 5)


async def test_a_row_being_written_means_no_password_and_no_waiting_with_locks(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, _ = await _telnet_node(fac, settings)
    async with fac() as db:
        node = await db.get(Node, nid)
        assert node is not None
        used = (await access.resolve_accesses(db, SecretBox(settings.secret_key), node))[0]
        host = str(node.mgmt_ip)

    def gate_() -> AbstractAsyncContextManager[None]:
        return service._still_allowed(fac, settings, nid, host, used, None)

    async with fac() as holder:
        await holder.get(Node, nid, with_for_update=True)  # somebody is editing the node
        with pytest.raises(CliWithdrawnError, match="No se pudo comprobar"):
            async with gate_():
                pytest.fail("sent while the node was being edited")
        attempt = gate_()
        entered = asyncio.create_task(attempt.__aenter__())
        await asyncio.sleep(0.5)
        assert not entered.done()
    # the editor is gone: the retry goes on
    await asyncio.wait_for(entered, 5)
    await attempt.__aexit__(None, None, None)


@pytest.mark.parametrize("change", ["default_port", "higher_list", "site_port"])
async def test_a_new_inherited_value_waits_until_the_password_has_left(
    change: str,
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    """Review of d939461: what did not exist yet had no row to lock."""
    nid, site_id = await _telnet_node(fac, settings)
    async with fac() as db:
        node = await db.get(Node, nid)
        assert node is not None
        own = await pool.chain(db, "node", nid)
        before = await pool.chain(db, "default")
        await pool.set_chain(db, "node", nid, [])
        await pool.set_chain(db, "default", 0, own)
        await db.flush()
        await cli_lab.authorize(db, node)
        used = (await access.resolve_accesses(db, SecretBox(settings.secret_key), node))[0]
        host = str(node.mgmt_ip)
        await db.commit()

    async def writer() -> None:
        async with fac() as db:
            if change == "default_port":
                db.add(AppSetting(key="cli.default_port_telnet", value=2323))
            elif change == "higher_list":
                await pool.set_chain(db, "node", nid, own)
            else:
                site = await db.get(Site, site_id)
                assert site is not None
                site.cli_port = 2323
            await db.commit()

    async def other_settings() -> None:  # heartbeats and counters never wait
        async with fac() as db:
            db.add(AppSetting(key="poller.load.gate-test", value=1))
            await db.flush()
            await db.rollback()

    try:
        async with service._still_allowed(fac, settings, nid, host, used, None):
            changing = asyncio.create_task(writer())
            done, _pending = await asyncio.wait({changing}, timeout=1.0)
            assert not done
            await asyncio.wait_for(other_settings(), 2)
        await asyncio.wait_for(changing, 5)
    finally:
        async with fac() as db:
            row = await db.get(AppSetting, "cli.default_port_telnet")
            if row is not None:
                await db.delete(row)
            await pool.set_chain(db, "default", 0, before)
            await db.commit()


async def test_authorizing_while_the_node_is_edited_does_not_deadlock(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, _ = await _telnet_node(fac, settings)
    async with fac() as db:  # a node nobody ever authorized: no row yet
        await db.execute(delete(NodeCliConsent).where(NodeCliConsent.node_id == nid))
        await db.commit()

    async def authorize() -> bool:
        async with fac() as db:
            ok = await consent.grant(db, nid, consent.TELNET, {"a": 1}, None, "adm", seen=0)
            await db.commit()
            return ok

    async with fac() as editor:
        node = await editor.get(Node, nid, with_for_update=True)
        assert node is not None
        granting = asyncio.create_task(authorize())
        await asyncio.sleep(0.5)
        node.cli_port = 2323  # voids the authorization, in the same table
        await asyncio.wait_for(editor.commit(), 5)
    assert await asyncio.wait_for(granting, 5) is False


async def test_over_ssh_the_lock_is_released_only_after_the_password_is_written(
    monkeypatch: pytest.MonkeyPatch,
    device: Device,  # noqa: F811
) -> None:
    order: list[str] = []
    real = asyncssh.SSHClientConnection.send_userauth_packet

    def spy(self: Any, pkttype: int, *args: bytes, **kwargs: Any) -> None:
        if any(b"pw-of-the-test" in a for a in args):
            order.append("sent")
        real(self, pkttype, *args, **kwargs)

    monkeypatch.setattr(asyncssh.SSHClientConnection, "send_userauth_packet", spy)

    @contextlib.asynccontextmanager
    async def held(_fingerprint: str) -> AsyncIterator[None]:
        order.append("locked")
        try:
            yield
        finally:
            order.append("released")

    trusted = {device.port: {device.fingerprint: "ssh-ed25519"}}
    with pytest.raises(CliAuthError):
        await SshTransport.open(
            "127.0.0.1", device.port, "u", "pw-of-the-test", 5,
            hk.HostKeyCheck(1, trusted), held,
        )  # fmt: skip
    assert order[:3] == ["locked", "sent", "released"], order


# --- review of d69d07c ----------------------------------------------------------------


async def _gate_sessions_left(fac: async_sessionmaker[AsyncSession]) -> int:  # noqa: F811
    async with fac() as db:
        return int(
            await db.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND application_name = 'zt-nms-cli-gate'"
                )
            )
        )


async def _sender(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
    nid: int,
) -> Callable[[], AbstractAsyncContextManager[None]]:
    async with fac() as db:
        node = await db.get(Node, nid)
        assert node is not None
        used = (await access.resolve_accesses(db, SecretBox(settings.secret_key), node))[0]
        host = str(node.mgmt_ip)
    own = gate.sessions(fac.kw["bind"])
    return lambda: service._still_allowed(own, settings, nid, host, used, None)


async def test_a_default_renamed_away_waits_and_voids(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, _ = await _telnet_node(fac, settings)
    async with fac() as db:
        node = await db.get(Node, nid)
        assert node is not None
        db.add(AppSetting(key="cli.default_port_telnet", value=23))
        await db.flush()
        await cli_lab.authorize(db, node)
        await db.commit()
    gate_ = await _sender(fac, settings, nid)

    async def rename() -> None:
        async with fac() as db:
            await db.execute(
                text(
                    "UPDATE app_setting SET key = 'x.parked' WHERE key = 'cli.default_port_telnet'"
                )
            )
            await db.commit()

    try:
        async with gate_():
            renaming = asyncio.create_task(rename())
            done, _pending = await asyncio.wait({renaming}, timeout=1.0)
            assert not done
        await asyncio.wait_for(renaming, 5)
        async with fac() as db:
            assert not await _is_granted(db, nid)
    finally:
        async with fac() as db:
            await db.execute(
                text("DELETE FROM app_setting WHERE key IN ('x.parked', 'cli.default_port_telnet')")
            )
            await db.commit()


@pytest.mark.parametrize("table", ["app_setting", "cli_credential_link"])
async def test_truncating_voids_the_authorizations(
    table: str,
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, _ = await _telnet_node(fac, settings)
    async with fac() as db:
        await db.execute(text(f"TRUNCATE {table}"))
        binding = await db.scalar(
            select(NodeCliConsent.binding).where(
                NodeCliConsent.node_id == nid, NodeCliConsent.kind == consent.TELNET
            )
        )
        assert binding is None
        await db.rollback()  # the shared test database keeps its rows


async def test_a_cancelled_wait_leaves_no_connection_or_lock(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, _ = await _telnet_node(fac, settings)
    gate_ = await _sender(fac, settings, nid)
    async with fac() as holder:
        await holder.get(Node, nid, with_for_update=True)
        for delay in (0.0, 0.01, 0.05, 0.3):  # connecting, locking, between retries
            attempt = asyncio.create_task(gate_().__aenter__())
            await asyncio.sleep(delay)
            attempt.cancel()
            with contextlib.suppress(asyncio.CancelledError, CliWithdrawnError):
                await attempt
    await asyncio.sleep(0.5)
    assert await _gate_sessions_left(fac) == 0
    async with gate_():  # and nothing is left locked
        pass


async def test_the_check_does_not_depend_on_the_application_pool(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, _ = await _telnet_node(fac, settings)
    engine = create_engine(settings, pool_size=1)
    small = create_session_factory(engine)
    try:
        gate_ = await _sender(small, settings, nid)
        held = [small() for _ in range(11)]  # pool 1 + overflow 10: nothing left
        try:
            for db in held:
                await db.execute(text("SELECT 1"))
            async with asyncio.timeout(5), gate_():
                pass
        finally:
            for db in held:
                await db.close()
    finally:
        await engine.dispose()


async def test_changes_over_many_nodes_wait_for_each_other(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    await _telnet_node(fac, settings)

    async def delete_none() -> None:
        async with fac() as db:
            await deletion.delete_nodes(db, [-1])
            await db.rollback()

    async with fac() as first:
        await bulk_lock.serialize(first)
        second = asyncio.create_task(delete_none())
        done, _pending = await asyncio.wait({second}, timeout=1.0)
        assert not done
        await first.rollback()
    await asyncio.wait_for(second, 5)


async def test_a_default_change_does_not_deadlock_with_an_edit_of_a_node(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, site_id = await _telnet_node(fac, settings)
    async with fac() as db:  # inherits the port, and nobody ever authorized it: no row yet
        site = await db.get(Site, site_id)
        assert site is not None
        node = await db.get(Node, nid)
        assert node is not None
        site.cli_port = node.cli_port = None
        await db.flush()
        await db.execute(delete(NodeCliConsent).where(NodeCliConsent.node_id == nid))
        await db.commit()

    async def change_default() -> None:
        async with fac() as db:
            db.add(AppSetting(key="cli.default_port_telnet", value=2323))
            await db.commit()

    try:
        async with fac() as editor:
            node = await editor.get(Node, nid, with_for_update=True)
            assert node is not None
            changing = asyncio.create_task(change_default())
            await asyncio.sleep(0.5)
            node.mgmt_ip = "198.18.250.19"  # voids the authorization of this node
            await asyncio.wait_for(editor.commit(), 5)
        await asyncio.wait_for(changing, 5)
    finally:
        async with fac() as db:
            await db.execute(text("DELETE FROM app_setting WHERE key = 'cli.default_port_telnet'"))
            await db.commit()


async def test_no_password_is_queued_behind_a_key_exchange(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The device starts a real key exchange while the check runs: asyncssh would keep the
    password for later, after the lock is gone."""
    served: list[asyncssh.SSHServerConnection] = []
    sent: list[bytes] = []
    real = asyncssh.SSHClientConnection.send_userauth_packet

    def spy(self: Any, pkttype: int, *args: bytes, **kwargs: Any) -> None:
        sent.extend(a for a in args if b"pw-of-the-test" in a)
        real(self, pkttype, *args, **kwargs)

    monkeypatch.setattr(asyncssh.SSHClientConnection, "send_userauth_packet", spy)

    class Srv(asyncssh.SSHServer):
        def connection_made(self, conn: asyncssh.SSHServerConnection) -> None:
            served.append(conn)

        def begin_auth(self, username: str) -> bool:
            return True

        def password_auth_supported(self) -> bool:
            return True

    key = asyncssh.generate_private_key("ssh-ed25519")
    server = await asyncssh.create_server(Srv, "127.0.0.1", 0, server_host_keys=[key])
    port = server.sockets[0].getsockname()[1]
    fingerprint = key.get_fingerprint("sha256")

    @contextlib.asynccontextmanager
    async def held(_fingerprint: str) -> AsyncIterator[None]:
        served[-1]._send_kexinit()
        served[-1]._transport.pause_reading()  # type: ignore[union-attr]  # never finishes
        await asyncio.sleep(0.5)
        yield

    try:
        with pytest.raises(CliWithdrawnError, match="renegociando"):
            await SshTransport.open(
                "127.0.0.1", port, "u", "pw-of-the-test", 3,
                hk.HostKeyCheck(1, {port: {fingerprint: "ssh-ed25519"}}), held,
            )  # fmt: skip
    finally:
        server.close()
    assert sent == []


async def test_each_authorization_of_a_batch_is_confirmed_on_its_own(
    settings_clean: Settings,  # noqa: F811
) -> None:
    settings = settings_clean
    ids = await _lab_node_ids(settings)
    first, second = sorted([ids["zt-atn-sim"], ids["zt-xr-sim"]])
    engine = create_engine(settings, pool_size=3)
    fac = create_session_factory(engine)  # noqa: F811
    try:
        async with fac() as db:
            for nid in (first, second):
                node = await db.get(Node, nid)
                assert node is not None
                node.cli_port = 2323
            await db.commit()
            wanted = {i.node.id: i for i in await consent.pending(db, [first, second])}
        values = [f"{n}:telnet:{wanted[n].token}" for n in (first, second)]

        def post() -> None:
            admin = make_user(settings, UserRole.ADMIN, tag="consent-lock")
            with client_for(settings, MODULES) as client:
                csrf = login(client, admin)
                client.post("/m/cli/consents", data={"csrf_token": csrf, "item": values})

        async with fac() as holder:  # a change of the defaults holds the second node's row
            await holder.execute(
                select(NodeCliConsent).where(NodeCliConsent.node_id == second).with_for_update()
            )
            posting = asyncio.create_task(asyncio.to_thread(post))
            granted = False
            for _ in range(60):
                await asyncio.sleep(0.25)
                async with fac() as db:
                    row = await db.get(NodeCliConsent, (first, consent.TELNET))
                    granted = row is not None and row.binding is not None
                if granted:
                    break
            assert granted and not posting.done()  # the first is committed, nothing is held
        await asyncio.wait_for(posting, 15)
    finally:
        await engine.dispose()
        await _lab_clean(settings)


@pytest.mark.parametrize("stall", ["window", "key_exchange", "none"])
async def test_a_password_on_the_channel_leaves_now_or_never(stall: str) -> None:
    """The login of a device behind a console is written on an open SSH channel."""
    received: list[str] = []
    served: list[asyncssh.SSHServerConnection] = []

    async def shell(process: asyncssh.SSHServerProcess[str]) -> None:
        with contextlib.suppress(Exception):
            while data := await process.stdin.read(100):
                received.append(data)

    class Srv(asyncssh.SSHServer):
        def connection_made(self, conn: asyncssh.SSHServerConnection) -> None:
            served.append(conn)

        def begin_auth(self, username: str) -> bool:
            return False

    key = asyncssh.generate_private_key("ssh-ed25519")
    server = await asyncssh.create_server(
        Srv, "127.0.0.1", 0, server_host_keys=[key], process_factory=shell,
        window=8 if stall == "window" else 65536,
    )  # fmt: skip
    port = server.sockets[0].getsockname()[1]
    try:
        conn = await asyncssh.connect(
            "127.0.0.1", port, username="u", known_hosts=None, client_keys=None, agent_path=None
        )
        transport = SshTransport(conn, await conn.create_process(term_type="vt100"))
        await asyncio.sleep(0.3)
        if stall == "key_exchange":
            served[-1]._send_kexinit()
            served[-1]._transport.pause_reading()  # type: ignore[union-attr]
            await asyncio.sleep(0.3)
        if stall == "none":
            transport.write_secret("pw-of-the-test\r")
        else:
            with pytest.raises(CliWithdrawnError, match="en cola"):
                transport.write_secret("pw-of-the-test\r")
        await asyncio.sleep(0.5)
        conn.close()
    finally:
        server.close()
    assert ("pw-of-the-test" in "".join(received)) is (stall == "none")
    assert stall == "none" or "pw-" not in "".join(received)


def test_telnet_drops_what_the_socket_did_not_take() -> None:
    class Socket:
        def __init__(self, left: int) -> None:
            self.left, self.written, self.aborted = left, b"", False

        def is_closing(self) -> bool:
            return False

        def get_write_buffer_size(self) -> int:
            return self.left if self.written else 0

        def abort(self) -> None:
            self.aborted = True

    for left in (0, 5):
        sock = Socket(left)

        class Writer:
            transport = sock

            def write(self, data: bytes, to: Socket = sock) -> None:
                to.written += data

        line = TelnetTransport(None, Writer())  # type: ignore[arg-type]
        if left:
            with pytest.raises(CliWithdrawnError):
                line.write_secret("pw\r\n")
        else:
            line.write_secret("pw\r\n")
        assert sock.aborted is bool(left)


@pytest.mark.parametrize("change", ["move", "console_server"])
async def test_a_change_waiting_its_turn_holds_nothing(
    change: str,
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    """Review of e00dd1a: moving nodes held them and then queued to clean up the emptied site."""
    nid, _ = await _telnet_node(fac, settings)

    async def other() -> None:
        async with fac() as db:
            if change == "move":
                await node_sites.move_nodes(db, [nid], "ZZQQ01")
            else:
                server = ConsoleServer(name="gate-test", host="198.18.9.9", method="telnet")
                db.add(server)
                await db.flush()
                await console_inv.save_server(
                    db, server=server, name="gate-test", host="198.18.9.10", method="telnet",
                    credential_id=None, note="",
                )  # fmt: skip
            await db.rollback()

    async with fac() as first:
        await bulk_lock.serialize(first)
        second = asyncio.create_task(other())
        done, _pending = await asyncio.wait({second}, timeout=1.0)
        assert not done
        async with asyncio.timeout(3):  # the owner of the queue gets the node
            assert await first.get(Node, nid, with_for_update=True) is not None
        await first.rollback()
    await asyncio.wait_for(second, 5)


@pytest.mark.parametrize("method", ["password", "keyboard-interactive"])
async def test_a_login_password_stuck_behind_a_backlog_is_never_delivered(
    method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of 0407d9e: a congested socket kept the packet, and it left after the lock."""
    served: list[asyncssh.SSHServerConnection] = []
    clients: list[asyncssh.SSHClientConnection] = []
    received: list[str] = []
    made = asyncssh.SSHClientConnection.connection_made

    def spy(self: Any, transport: Any) -> None:
        clients.append(self)
        made(self, transport)

    monkeypatch.setattr(asyncssh.SSHClientConnection, "connection_made", spy)

    class Srv(asyncssh.SSHServer):
        def connection_made(self, conn: asyncssh.SSHServerConnection) -> None:
            served.append(conn)

        def begin_auth(self, username: str) -> bool:
            return True

        def password_auth_supported(self) -> bool:
            return method == "password"

        def validate_password(self, username: str, password: str) -> bool:
            received.append(password)
            return False

        def kbdint_auth_supported(self) -> bool:
            return method == "keyboard-interactive"

        def get_kbdint_challenge(self, username: str, lang: str, submethods: str) -> Any:
            return "", "", "", [("Password:", False)]

        def validate_kbdint_response(self, username: str, responses: Any) -> bool:
            received.extend(responses)
            return False

    key = asyncssh.generate_private_key("ssh-ed25519")
    server = await asyncssh.create_server(Srv, "127.0.0.1", 0, server_host_keys=[key])
    port = server.sockets[0].getsockname()[1]
    fingerprint = key.get_fingerprint("sha256")

    @contextlib.asynccontextmanager
    async def held(_fingerprint: str) -> AsyncIterator[None]:
        served[-1]._transport.pause_reading()  # type: ignore[union-attr]
        # fill the socket: whatever is written next waits inside this process
        clients[-1].send_packet(2, asyncssh.packet.String(bytes(30_000_000)))  # SSH_MSG_IGNORE
        assert clients[-1]._transport.get_write_buffer_size()  # type: ignore[union-attr]
        try:
            yield
        finally:
            served[-1]._transport.resume_reading()  # type: ignore[union-attr]  # after the lock

    try:
        with pytest.raises(CliWithdrawnError, match="en cola"):
            await SshTransport.open(
                "127.0.0.1", port, "u", "pw-of-the-test", 5,
                hk.HostKeyCheck(1, {port: {fingerprint: "ssh-ed25519"}}), held,
            )  # fmt: skip
        await asyncio.sleep(1)
    finally:
        server.close()
    assert received == []


async def test_deleting_a_node_does_not_deadlock_with_saving_its_access(
    fac: async_sessionmaker[AsyncSession],  # noqa: F811
    settings: Settings,
) -> None:
    nid, _ = await _telnet_node(fac, settings)

    async def delete_it() -> None:
        async with fac() as db:
            await deletion.delete_nodes(db, [nid])
            await db.rollback()  # the lab node stays

    async with fac() as editor:  # as node_access_save: the node first, then its list
        node = await editor.get(Node, nid, with_for_update={"key_share": True})
        assert node is not None
        deleting = asyncio.create_task(delete_it())
        await asyncio.sleep(0.8)
        assert not deleting.done()
        async with asyncio.timeout(5):
            await pool.set_chain(editor, "node", nid, [])
        await editor.rollback()
    await asyncio.wait_for(deleting, 5)


@pytest.mark.parametrize("directive", ["ProxyCommand false", "ProxyJump nobody@192.0.2.1"])
async def test_a_local_ssh_config_never_diverts_a_connection(
    directive: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of a861587: through a jump the password could wait out of sight of the check."""
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "config").write_text(f"Host *\n  {directive}\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    received: list[str] = []

    class Srv(asyncssh.SSHServer):
        def begin_auth(self, username: str) -> bool:
            return True

        def password_auth_supported(self) -> bool:
            return True

        def validate_password(self, username: str, password: str) -> bool:
            received.append(password)
            return False

    key = asyncssh.generate_private_key("ssh-ed25519")
    server = await asyncssh.create_server(Srv, "127.0.0.1", 0, server_host_keys=[key])
    port = server.sockets[0].getsockname()[1]
    fingerprint = key.get_fingerprint("sha256")

    @contextlib.asynccontextmanager
    async def held(_fingerprint: str) -> AsyncIterator[None]:
        yield

    try:
        with pytest.raises(CliAuthError):  # it reached the device itself
            await SshTransport.open(
                "127.0.0.1", port, "u", "pw-of-the-test", 5,
                hk.HostKeyCheck(1, {port: {fingerprint: "ssh-ed25519"}}), held,
            )  # fmt: skip
    finally:
        server.close()
    assert received and set(received) == {"pw-of-the-test"}


def test_every_ssh_connection_of_the_product_ignores_local_ssh_config() -> None:
    calls = []
    for path in Path("src/ztnms").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "asyncssh"
                and node.func.attr in ("connect", "get_server_host_key")
            ):
                config = [k.value for k in node.keywords if k.arg == "config"]
                ignored = bool(config) and ast.unparse(config[0]) == "None"
                calls.append((str(path), node.lineno, ignored))
    assert len(calls) == 3 and all(ignored for *_, ignored in calls), calls
