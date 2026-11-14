"""Catalog page: categories with counts, interface filters, activate recommended, select by item,
interval per category; viewers can look but not change; everything audited."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from tests.integration.test_web_discovery import add_node, create_credential, create_site
from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user
from ztnms.core.config import Settings
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
        yield c
    cleanup(settings)


def _section(html: str, category: str) -> str:
    """The HTML of one category's collapsible group."""
    m = re.search(rf'<details class="cat" id="cat-{category}".*?</details>', html, re.S)
    assert m, f"no group for {category}"
    return m.group(0)


def _ids(html: str, name: str) -> list[str]:
    return re.findall(rf'name="{name}" value="(\d+)"', html)


def test_catalog_page_and_selection(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.OPERATOR))
    web.cookies.clear()
    admin = login(web, make_user(settings, UserRole.ADMIN))
    cred = create_credential(web, admin, f"{PREFIX}atn", version="v2c", community="zt-huawei")
    site = create_site(web, admin, f"{PREFIX}Sitio catálogo", cred)
    node = add_node(web, admin, "172.31.10.22", site, None)
    web.cookies.clear()
    token = login(web, make_user(settings, UserRole.OPERATOR))

    page = web.get(f"/inventory/nodes/{node}").text
    assert "Catálogo" in page
    assert "Último re-discovery" in page  # M10: the section exists even before a second discovery
    assert "Todavía no hubo un segundo discovery" in page
    assert f"/inventory/nodes/{node}/catalog?category=mpls" in page
    html = web.get(f"/inventory/nodes/{node}/catalog?category=interfaces").text
    assert "Interfaces" in html
    assert "MPLS" in html
    assert "Ópticas" in html
    all_ifaces = len(_ids(_section(html, "interfaces"), "shown"))
    up_only = web.get(f"/inventory/nodes/{node}/catalog?category=interfaces&up=1&physical=1").text
    assert "GigabitEthernet0/2/3" not in _section(up_only, "interfaces")  # down
    assert "Eth-Trunk1" not in _section(up_only, "interfaces")  # not physical
    assert 0 < len(_ids(_section(up_only, "interfaces"), "shown")) < all_ifaces
    lldp_only = web.get(f"/inventory/nodes/{node}/catalog?category=interfaces&lldp=1").text
    assert "GigabitEthernet0/2/0" in _section(lldp_only, "interfaces")
    assert "GigabitEthernet0/2/2" not in _section(lldp_only, "interfaces")

    # M10: all categories on ONE page: collapsible, select-all, quick filters.
    assert html.count('<details class="cat"') >= 3
    assert "data-select-all" in html  # the operator can select a whole category
    assert "Solo interfaces UP" in html
    assert "Solo con tráfico &gt; 0" in html
    assert "Solo ópticas con valores" in html
    assert "★" in html
    assert "/static/js/catalog.js" in html
    optics = web.get(f"/inventory/nodes/{node}/catalog?values=1").text
    assert "Ópticas" in optics

    # Activate recommended MPLS items, then deselect one by item.
    mpls = _section(web.get(f"/inventory/nodes/{node}/catalog?category=mpls").text, "mpls")
    shown = _ids(mpls, "shown")
    r = web.post(
        f"/inventory/nodes/{node}/catalog/mpls",
        data={
            "csrf_token": token,
            "action": "recommended",
            "shown": shown,
            "category_interval": "120",
        },
    )
    assert r.status_code == 303
    mpls = _section(web.get(r.headers["location"]).text, "mpls")
    checked = re.findall(r'name="item" value="(\d+)" checked', mpls)
    assert 0 < len(checked) <= len(shown)
    keep = checked[1:]
    r = web.post(
        f"/inventory/nodes/{node}/catalog/mpls",
        data={"csrf_token": token, "action": "save", "shown": shown, "item": keep},
    )
    assert "saved=0-1" in r.headers["location"]
    bad = web.post(
        f"/inventory/nodes/{node}/catalog/mpls",
        data={"csrf_token": token, "action": "save", "shown": shown, "category_interval": "5"},
    )
    assert bad.status_code == 400

    web.cookies.clear()
    viewer = login(web, make_user(settings, UserRole.VIEWER))
    assert web.get(f"/inventory/nodes/{node}/catalog").status_code == 200
    denied = web.post(
        f"/inventory/nodes/{node}/catalog/mpls",
        data={"csrf_token": viewer, "action": "all", "shown": shown},
    )
    assert denied.status_code == 403


def test_node_detail_shows_the_last_rediscovery_diff(web: TestClient, settings: Settings) -> None:
    from datetime import UTC, datetime

    from sqlalchemy import select

    from tests.integration.webtools import run
    from ztnms.core.db import create_engine, create_session_factory
    from ztnms.core.models import Node
    from ztnms.modules.discovery.diff import build_diff

    admin = login(web, make_user(settings, UserRole.ADMIN))
    cred = create_credential(web, admin, f"{PREFIX}rdc", version="v2c", community="zt-huawei")
    site = create_site(web, admin, f"{PREFIX}Sitio rediscovery", cred)
    node = add_node(web, admin, "172.31.10.22", site, None)
    diff = build_diff(
        ["interface:Eth9/9", "vrf:CLIENTE-NUEVO", "bgp_peer:10.9.9.9"],
        ["optic:SFP-VIEJA"],
        [],
        [],
        activated=4,
    )

    async def store() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                row = (await db.execute(select(Node).where(Node.id == node))).scalar_one()
                row.attrs = {
                    **(row.attrs or {}),
                    "rediscovery": {"at": datetime.now(UTC).isoformat(), "diff": diff},
                }
                await db.commit()
        finally:
            await engine.dispose()

    run(store())
    page = web.get(f"/inventory/nodes/{node}").text
    assert "Último re-discovery" in page
    assert "hubo cambios" in page
    assert "Interfaces nuevas" in page
    assert "Eth9/9" in page
    assert "VRF nuevas" in page
    assert "CLIENTE-NUEVO" in page
    assert "Peers BGP nuevos" in page
    assert "Ópticas retiradas" in page
    assert "4 ítem(s) activados por política" in page
