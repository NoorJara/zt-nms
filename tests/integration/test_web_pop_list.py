"""POP list: the name is text; the node count and «Editar» go to different places and say so."""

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


def test_the_name_is_plain_text_the_node_count_goes_to_the_nodes_and_edit_to_the_form(
    web: TestClient, settings: Settings
) -> None:
    sid = run(_pop(settings))
    login(web, make_user(settings, UserRole.ADMIN))
    html = web.get("/inventory/pops", params={"q": "TPL01"}).text
    assert f"<td>{PREFIX}lista pop</td>" in html  # the name is text, not a link
    assert f">{PREFIX}lista pop</a>" not in html
    edit = re.search(rf'<a href="(/inventory/pops/{sid})" title="([^"]+)">Editar</a>', html)
    assert edit, "the edit link is missing"
    assert "transporte" in edit.group(2)
    assert "lleva a los nodos del POP" in html  # the page explains the difference
    assert web.get(edit.group(1)).status_code == 200
    # a POP with no nodes shows a plain 0; with nodes the count is the link to them
    assert f'href="/inventory/nodes?site={sid}"' not in html
    run(_node(settings, sid))
    html = web.get("/inventory/pops", params={"q": "TPL01"}).text
    link = re.search(rf'<a href="(/inventory/nodes\?site={sid})" title="([^"]+)"[^>]*>1</a>', html)
    assert link, "the node count is not a link"
    assert "1 nodo(s)" in link.group(2)
    assert web.get(link.group(1)).status_code == 200


async def _node(settings: Settings, site_id: int) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await inv.create_node(
                db, mgmt_ip="198.18.220.1", site_id=site_id, role=inv.NodeRole.OTHER,
                snmp_credential_id=None,
            )  # fmt: skip
            await db.commit()
    finally:
        await engine.dispose()
