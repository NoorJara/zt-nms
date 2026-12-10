# ruff: noqa: PT018
"""No credential over Telnet or a SAFE line without an admin's authorization (ADR-111)."""

import pytest
from sqlalchemy import select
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
from tests.integration.webtools import client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.models import AuditLog, ConsoleServer, Node
from ztnms.core.roles import UserRole
from ztnms.modules.cli import consent, console, service
from ztnms.modules.cli.access import ClearTextNotAuthorizedError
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
    from ztnms.core.db import create_engine, create_session_factory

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
