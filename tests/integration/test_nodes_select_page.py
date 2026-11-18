# ruff: noqa: E501
"""Inventario → Nodos: the header checkbox «Seleccionar todos los de esta página» over a list of 4
pages. The list is paginated on the server, so the page only carries its own rows: the checkbox (which
drives the existing ``.node-pick`` boxes) can only reach them. Synthetic nodes 198.18.248.x, POP TXS01."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
N = 40  # 4 pages of 10


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico == "TXS01")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico == "TXS01"))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="sel", nemonico="TXS01")
            db.add(site)
            await db.flush()
            for i in range(1, N + 1):
                db.add(Node(mgmt_ip=f"198.18.248.{i}", role="otro", site_id=site.id))
            await db.commit()
            return site.id
    finally:
        await engine.dispose()


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    run(_wipe(settings))
    cleanup(settings)
    with client_for(settings, MODULES) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


def _page(web: TestClient, site: int, page: int) -> str:
    r = web.get(f"/inventory/nodes?site={site}&per_page=10&page={page}")
    assert r.status_code == 200
    return r.text


def _picks(html: str) -> list[int]:
    return [
        int(x) for x in re.findall(r'class="node-pick" name="node_ids"[^>]*value="(\d+)"', html)
    ]


def test_the_header_checkbox_exists_and_only_covers_the_rows_of_the_page(
    web: TestClient, settings: Settings
) -> None:
    site = run(_seed(settings))
    login(web, make_user(settings, UserRole.ADMIN))
    first = _page(web, site, 1)
    assert "página 1 de 4" in first
    assert first.count('id="node-pick-all"') == 1  # in the header of the selection column
    assert 'aria-label="Seleccionar todos los de esta página"' in first
    assert "/static/js/node_select.js" in first  # the script (CSP: script-src 'self')
    ids1 = _picks(first)
    assert len(ids1) == 10  # the page holds 10 of the 40: the checkbox can only reach those
    # the header box has no name: it never travels with a bulk action
    head = re.search(r'<input type="checkbox" id="node-pick-all"[^>]*>', first)
    assert head is not None
    assert "name=" not in head.group(0)
    # every other page has its own, disjoint rows
    seen = set(ids1)
    for p in (2, 3, 4):
        ids = _picks(_page(web, site, p))
        assert len(ids) == 10
        assert not seen & set(ids)
        seen |= set(ids)
    assert len(seen) == N
    # the bulk actions keep reading the same boxes (the existing selection)
    assert first.count('hx-include=".node-pick:checked') >= 2
    assert 'form="bulkdel"' in first


def test_the_bulk_action_with_the_page_selected_reaches_only_that_page(
    web: TestClient, settings: Settings
) -> None:
    site = run(_seed(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    first = _page(web, site, 1)
    ids1 = _picks(first)
    # what the browser submits after ticking the header: the ten ids of page 1
    r = web.post(
        "/inventory/nodes/delete/preview",
        data={"csrf_token": csrf_from(first) or token, "node_ids": [str(i) for i in ids1]},
    )
    assert r.status_code == 200
    assert "Borrar 10 nodos" in r.text  # 10, not 40
    for other in _picks(_page(web, site, 2)):
        assert f'value="{other}"' not in r.text  # nothing of page 2
    # a filter narrows the page: the box only covers what the filter shows
    filtered = web.get(f"/inventory/nodes?site={site}&per_page=10&q=198.18.248.1").text
    assert 0 < len(_picks(filtered)) < 10 + 1
