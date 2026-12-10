"""The CLI list says whether a node opens without configuring anything, from the configuration, the
SSH identity and the last real attempt (nothing is probed)."""

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from tests.integration.test_web_cli import (
    MODULES,
    _lab_clean,
    _lab_node_ids,
    settings_clean,  # noqa: F401 - fixture
)
from tests.integration.webtools import client_for, login, make_user, run
from ztnms.core import cli_credentials as pool
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CliCredential, Node, NodeCliReach, SshHostKey
from ztnms.core.roles import UserRole
from ztnms.modules.cli import reach
from ztnms.modules.cli.access import encrypt_secret


def _chip(page: str, node_id: int) -> str:
    cell = re.search(rf'<a href="/m/cli/nodes/{node_id}" title="[^"]*"><span[^>]*>([^<]*)<', page)
    assert cell, f"no CLI cell for node {node_id}"
    return cell.group(1)


async def _set(settings: Settings, node_id: int, **values: object) -> str:
    """Change fields of a node; returns the address it had before."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = (await db.execute(select(Node).where(Node.id == node_id))).scalar_one()
            before = str(node.mgmt_ip)
            for key, value in values.items():
                setattr(node, key, value)
            await db.commit()
            return before
    finally:
        await engine.dispose()


async def _secret(settings: Settings, node_id: int, blob: bytes | None = None) -> bytes:
    """Save a wrong password (or put ``blob`` back); returns what was stored before."""
    box = SecretBox(settings.secret_key)
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            cred_id = (await pool.chain(db, "node", node_id))[0]
            cred = await db.get(CliCredential, cred_id)
            assert cred is not None
            before = cred.secret_enc
            cred.secret_enc = blob or encrypt_secret(box, "clave-equivocada", None)
            await db.commit()
            return before
    finally:
        await engine.dispose()


async def _add_key(settings: Settings, node_id: int, port: int, fp: str, state: str) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            db.add(
                SshHostKey(
                    node_id=node_id, port=port, fingerprint=fp, state=state, source="observed"
                )
            )
            await db.commit()
    finally:
        await engine.dispose()


def test_the_list_follows_what_really_happens_on_connection(settings_clean: Settings) -> None:  # noqa: F811
    settings = settings_clean
    ids = run(_lab_node_ids(settings))
    node = ids["zt-atn-sim"]
    operator = make_user(settings, UserRole.OPERATOR, tag="clireach")
    try:
        with client_for(settings, MODULES) as client:
            csrf = login(client, operator)

            def chip() -> str:
                return _chip(client.get("/m/cli/").text, node)

            def run_version() -> str:
                return client.post(
                    f"/m/cli/nodes/{node}/run", data={"key": "version", "csrf_token": csrf}
                ).text

            assert chip() == "Sin probar"  # configured, but nothing has connected yet
            page = client.get(f"/m/cli/nodes/{node}").text
            # one click: the command menu comes first, everything to configure is folded
            assert page.index("Consola de solo lectura") < page.index('id="acceso"')
            assert '<details class="advanced" id="acceso">' in page
            assert '<details class="advanced" id="consola">' in page
            assert 'name="key"' in page
            run_version()
            assert chip() == "Listo"

            # writing the node's attrs as discovery or a diagnosis does cannot erase the outcome
            run(_set(settings, node, attrs={"import_review": "x"}))
            assert chip() == "Listo"

            # a note belongs to what it was obtained with: address, port, password
            old_ip = run(_set(settings, node))
            run(_set(settings, node, mgmt_ip="198.18.250.7"))
            assert chip() == "Sin probar"
            run(_set(settings, node, mgmt_ip=old_ip))
            assert chip() == "Listo"
            good = run(_secret(settings, node))
            assert chip() == "Sin probar"
            run_version()
            assert chip() == "Configurar"  # the device rejected it
            run(_secret(settings, node, good))
            assert chip() == "Sin probar"  # the rejection was for the other password
            run_version()
            assert chip() == "Listo"

            run(_set(settings, node, cli_port=1))  # nothing listens there
            assert chip() == "Sin probar"  # not tried yet
            failed_run = run_version()
            assert "?configurar=1#acceso" in failed_run
            assert "?consola=1#consola" in failed_run
            assert chip() == "Sin acceso"
            failed = client.get(f"/m/cli/nodes/{node}?configurar=1").text
            assert '<details class="advanced" id="acceso" open>' in failed
            with_console = client.get(f"/m/cli/nodes/{node}?consola=1").text
            assert '<details class="advanced" id="consola" open>' in with_console

            run(_set(settings, node, cli_port=None))
            assert chip() == "Sin probar"  # the last attempt was on the other port
            run_version()
            assert chip() == "Listo"

            run(_set(settings, node, profile_id=None))
            assert chip() == "Sin comandos"
    finally:
        run(_lab_clean(settings))


def test_the_ssh_key_is_judged_on_the_port_that_will_be_used(settings_clean: Settings) -> None:  # noqa: F811
    settings = settings_clean
    ids = run(_lab_node_ids(settings))
    node = ids["zt-atn-sim"]
    operator = make_user(settings, UserRole.OPERATOR, tag="clikeys")
    try:
        with client_for(settings, MODULES) as client:
            login(client, operator)

            def chip() -> str:
                return _chip(client.get("/m/cli/").text, node)

            run(_set(settings, node, cli_method="ssh"))
            assert chip() == "Aceptar clave"
            run(_add_key(settings, node, 2222, "SHA256:other-port", "trusted"))
            assert chip() == "Aceptar clave"  # a key of another port says nothing about port 22
            run(_add_key(settings, node, 22, "SHA256:this-port", "trusted"))
            assert chip() == "Sin probar"
            run(_add_key(settings, node, 2222, "SHA256:other-new", "pending"))
            assert chip() == "Sin probar"  # a change on another port does not block this one
            run(_add_key(settings, node, 22, "SHA256:this-new", "pending"))
            assert chip() == "Revisar clave"
    finally:
        run(_lab_clean(settings))


def test_an_attempt_that_ends_late_does_not_replace_a_newer_one(settings_clean: Settings) -> None:  # noqa: F811
    settings = settings_clean
    ids = run(_lab_node_ids(settings))
    node = ids["zt-atn-sim"]

    async def scenario() -> str:
        engine = create_engine(settings, pool_size=1)
        try:
            factory = create_session_factory(engine)
            now = datetime.now(UTC)
            await reach.remember(factory, node, reach.OK, {"n": 2}, now)
            await reach.remember(factory, node, reach.UNREACHABLE, {"n": 1}, now - timedelta(5))
            async with factory() as db:
                row = await db.get(NodeCliReach, node)
                assert row is not None
                return row.state
        finally:
            await engine.dispose()

    try:
        assert run(scenario()) == reach.OK
    finally:
        run(_lab_clean(settings))
