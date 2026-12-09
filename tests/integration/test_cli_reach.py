"""The CLI list says whether a node opens without configuring anything, from the configuration, the
SSH identity and the last real attempt (nothing is probed)."""

import re

from sqlalchemy import select

from tests.integration.test_web_cli import (
    MODULES,
    _lab_clean,
    _lab_node_ids,
    settings_clean,  # noqa: F401 - fixture
)
from tests.integration.webtools import client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node
from ztnms.core.roles import UserRole


def _chip(page: str, node_id: int) -> str:
    cell = re.search(rf'<a href="/m/cli/nodes/{node_id}" title="[^"]*"><span[^>]*>([^<]*)<', page)
    assert cell, f"no CLI cell for node {node_id}"
    return cell.group(1)


async def _set(settings: Settings, node_id: int, **values: object) -> dict[str, object]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = (await db.execute(select(Node).where(Node.id == node_id))).scalar_one()
            for key, value in values.items():
                setattr(node, key, value)
            attrs = dict(node.attrs or {})
            await db.commit()
            return attrs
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
            assert _chip(client.get("/m/cli/").text, node) == "Listo"
            page = client.get(f"/m/cli/nodes/{node}").text
            # one click: the command menu comes first, everything to configure is folded
            assert page.index("Consola de solo lectura") < page.index('id="acceso"')
            assert '<details class="advanced" id="acceso">' in page
            assert '<details class="advanced" id="consola">' in page
            assert 'name="key"' in page

            def run_version() -> str:
                return client.post(
                    f"/m/cli/nodes/{node}/run", data={"key": "version", "csrf_token": csrf}
                ).text

            run(_set(settings, node, cli_port=1))  # nothing listens there
            assert _chip(client.get("/m/cli/").text, node) == "Listo"  # not tried yet
            assert "?configurar=1" in run_version()
            assert _chip(client.get("/m/cli/").text, node) == "Sin acceso"
            failed = client.get(f"/m/cli/nodes/{node}").text
            assert '<details class="advanced" id="acceso" open>' in failed

            run(_set(settings, node, cli_port=None))  # the note belonged to the other port
            assert _chip(client.get("/m/cli/").text, node) == "Listo"
            run_version()
            attrs = run(_set(settings, node))
            assert attrs["cli_reach"]["state"] == "ok"  # type: ignore[index]

            run(_set(settings, node, cli_method="none"))
            assert _chip(client.get("/m/cli/").text, node) == "Sin acceso"
            run(_set(settings, node, cli_method="ssh"))  # an SSH key nobody accepted yet
            assert _chip(client.get("/m/cli/").text, node) in ("Aceptar clave", "Sin acceso")
            run(_set(settings, node, cli_method=None))
    finally:
        run(_lab_clean(settings))
