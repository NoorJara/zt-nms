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


def _ids(html: str, name: str) -> list[str]:
    return re.findall(rf'name="{name}" value="(\d+)"', html)


def test_catalog_page_and_selection(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.OPERATOR))
    web.cookies.clear()
    admin = login(web, make_user(settings, UserRole.ADMIN))
    cred = create_credential(
        web, admin, f"{PREFIX}atn", version="v2c", community="zt-huawei-atn-sim"
    )
    site = create_site(web, admin, f"{PREFIX}Sitio catálogo", cred)
    node = add_node(web, admin, "172.31.10.22", site, None)
    web.cookies.clear()
    token = login(web, make_user(settings, UserRole.OPERATOR))

    page = web.get(f"/inventory/nodes/{node}").text
    assert "Catálogo" in page
    assert f"/inventory/nodes/{node}/catalog?category=mpls" in page
    html = web.get(f"/inventory/nodes/{node}/catalog?category=interfaces").text
    assert "Interfaces" in html
    assert "MPLS" in html
    assert "Ópticas" in html
    all_ifaces = len(_ids(html, "shown"))
    up_only = web.get(f"/inventory/nodes/{node}/catalog?category=interfaces&up=1&physical=1").text
    assert "GigabitEthernet0/2/3" not in up_only  # down
    assert "Eth-Trunk1" not in up_only  # not physical
    assert 0 < len(_ids(up_only, "shown")) < all_ifaces
    lldp_only = web.get(f"/inventory/nodes/{node}/catalog?category=interfaces&lldp=1").text
    assert "GigabitEthernet0/2/0" in lldp_only
    assert "GigabitEthernet0/2/2" not in lldp_only

    # Activate recommended MPLS items, then deselect one by item.
    mpls = web.get(f"/inventory/nodes/{node}/catalog?category=mpls").text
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
    mpls = web.get(r.headers["location"]).text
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
