"""POP list: the name link and «Editar» go to different places and say so."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
        yield c
    cleanup(settings)


async def _pop(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name=f"{PREFIX}lista pop")
            await pops.apply_fields(db, site, nemonico="TPL01")
            await db.commit()
            return site.id
    finally:
        await engine.dispose()


def test_name_goes_to_the_nodes_and_edit_to_the_form_and_both_say_so(
    web: TestClient, settings: Settings
) -> None:
    sid = run(_pop(settings))
    login(web, make_user(settings, UserRole.ADMIN))
    html = web.get("/inventory/pops", params={"q": "TPL01"}).text
    name = re.search(rf'<a href="([^"]+)" title="([^"]+)"[^>]*>{PREFIX}lista pop</a>', html)
    assert name, "the name link is missing"
    assert name.group(1) == f"/inventory/nodes?site={sid}"  # the nodes of the POP
    assert name.group(2) == "Ver los nodos de este POP"
    edit = re.search(rf'<a href="(/inventory/pops/{sid})" title="([^"]+)">Editar</a>', html)
    assert edit, "the edit link is missing"
    assert "transporte" in edit.group(2)
    assert "lleva a la lista de nodos del POP" in html  # the page explains the difference
    assert web.get(name.group(1)).status_code == 200
    assert web.get(edit.group(1)).status_code == 200
