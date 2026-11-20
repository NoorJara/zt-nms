"""Policy pages: admin only, save/inherit, effective policy with origin on the node page."""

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


def test_policies_admin_only(web: TestClient, settings: Settings) -> None:
    login(web, make_user(settings, UserRole.OPERATOR))
    assert web.get("/inventory/policies").status_code == 403
    assert web.get("/inventory/policies/global/all").status_code == 403


def test_save_policy_and_see_it_on_the_node(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    page = web.get("/inventory/policies")
    assert page.status_code == 200
    assert "primer discovery contra una red real" in page.text
    assert web.get("/inventory/policies/global/all").status_code == 200
    r = web.post(
        "/inventory/policies/global/all",
        data={"csrf_token": token, "catalog_mode": "auto", "discovery_parallel": "2"},
    )
    assert r.status_code == 303, r.text
    bad = web.post(
        "/inventory/policies/global/all", data={"csrf_token": token, "interval_base_s": "1"}
    )
    assert bad.status_code == 400
    assert "Política inválida" in bad.text

    cred = create_credential(web, token, f"{PREFIX}pol-v2c", version="v2c", community="zt-generic")
    site = create_site(web, token, f"{PREFIX}Sitio política", cred)
    r = web.post(
        f"/inventory/policies/site/{site}",
        data={"csrf_token": token, "discover_optics": "off", "rediscovery_hours": "6"},
    )
    assert r.status_code == 303
    node = add_node(web, token, "172.31.10.13", site, None)
    assert web.get(f"/inventory/policies/node/{node}").status_code == 200
    html = web.get(f"/inventory/nodes/{node}").text
    assert "Política efectiva" in html
    assert "Modo del catálogo" in html
    assert "auto" in html
    assert "Re-discovery cada (h)" in html
    assert web.get("/inventory/policies/role/inexistente").status_code == 404


def test_collection_window_preview_preserves_node_exception(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    cred = create_credential(web, token, f"{PREFIX}window", version="v2c", community="zt-generic")
    site = create_site(web, token, f"{PREFIX}Horario", cred)
    node = add_node(web, token, "198.18.247.1", site, None)
    url = f"/inventory/policies/site/{site}"
    data = {"csrf_token": token, "poll_window": "5 22:00-06:00 America/Santiago"}
    preview = web.post(url, data={**data, "preview": "1"})
    assert preview.status_code == 200
    assert "1 de 1 equipos cambian" in preview.text
    assert "198.18.247.1" in preview.text
    assert web.post(url, data=data).status_code == 303
    node_url = f"/inventory/policies/node/{node}/field/poll_window"
    preview = web.post(node_url, data={"csrf_token": token, "value": "siempre", "preview": "1"})
    assert preview.status_code == 200
    assert "Confirmar cambio" in preview.text
    assert web.post(node_url, data={"csrf_token": token, "value": "siempre"}).status_code == 200
    preview = web.post(url, data={**data, "poll_window": "6 22:00-06:00 UTC", "preview": "1"})
    assert "0 de 1 equipos cambian" in preview.text
