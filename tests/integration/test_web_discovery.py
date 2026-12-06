"""M2 through the web against the lab: credential profiles, sites, adding nodes of every vendor
(v2c and v3), 'test credentials', and migrating a site from v2c to v3 by changing only its
profile."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from tests.integration.webtools import (
    PREFIX,
    cleanup,
    client_for,
    drain,
    login,
    make_user,
    mnemo,
    nemo_of,
)
from ztnms.core.config import Settings
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

# ip, community, expected (vendor, family label, model, os, os_version)
LAB_V2C = [
    (
        "172.31.10.11",
        "zt-huawei",
        ("Huawei", "NetEngine 8000", "NetEngine 8000 M8", "VRP", "8.200"),
    ),
    ("172.31.10.17", "zt-huawei", ("Huawei", "NE40E / CX600", None, "VRP", None)),
    (
        "172.31.10.18",
        "zt-huawei",
        ("Huawei", "NE05E / NE08E (acceso)", "NE05E-SQ", "VRP", "8.220"),
    ),
    (
        "172.31.10.19",
        "zt-huawei-sw",
        ("Huawei", "Switch serie S", "S5720-56C-PWR-EI-AC", "VRP", "5.170"),
    ),
    (
        "172.31.10.20",
        "zt-huawei",
        ("Huawei", "Switch CloudEngine (CE)", "CE12804", "VRP", "8.150"),
    ),
    ("172.31.10.12", "zt-cisco", ("Cisco", None, "ASR920", "IOS-XE", "17.6.2")),
    ("172.31.10.14", "zt-raisecom", ("Raisecom", None, "RAX711-C-R", "ROS", "6.2.0")),
    ("172.31.10.15", "zt-ericsson", ("Ericsson", None, "SSR 8020", "IPOS", "18.1.1.9.98p30")),
    (
        "172.31.10.16",
        "zt-ericsson",
        ("Ericsson", "Microondas", "MINI-LINK TN", "MINI-LINK TN", None),
    ),
    ("172.31.10.13", "zt-generic", ("Linux (net-snmp)", None, None, "Linux", "6.1.0-28-amd64")),
]
V3_FIELDS = {
    "version": "v3",
    "username": "ztv3-sha512-aes256",
    "security_level": "authPriv",
    "auth_protocol": "SHA-512",
    "auth_key": "zt-lab-auth-512",
    "priv_protocol": "AES-256",
    "priv_key": "zt-lab-priv-256",
}


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
        yield c
    cleanup(settings)


def _id_after_post(r_location: str) -> int:
    m = re.search(r"/inventory/nodes/(\d+)", r_location)
    assert m, r_location
    return int(m.group(1))


def create_credential(c: TestClient, token: str, name: str, **fields: str) -> int:
    r = c.post("/inventory/credentials", data={"csrf_token": token, "name": name, **fields})
    assert r.status_code == 303, r.text
    page = c.get("/inventory/credentials").text
    m = re.search(rf"<td>{re.escape(name)}.*?/inventory/credentials/(\d+)\"", page, re.S)
    assert m, f"credential {name} not listed"
    return int(m.group(1))


def create_site(
    c: TestClient, token: str, name: str, cred_id: int | None = None, site_id: int | None = None
) -> int:
    data = {
        "csrf_token": token,
        "name": name,
        "region": "lab",
        "snmp_credential_id": str(cred_id or ""),
    }
    data["nemonico"] = mnemo(name)  # an edit repeats it: an empty field would clear it
    if site_id:
        data["id"] = str(site_id)
    r = c.post("/inventory/pops", data=data)
    assert r.status_code == 303, r.text
    page = c.get("/inventory/pops").text
    # the row of the POP: its name is plain text and «Editar» carries the id
    m = re.search(rf"<td>{re.escape(name)}</td>.*?/inventory/pops/(\d+)\"", page, re.S)
    assert m, f"site {name} not listed"
    return int(m.group(1))


def add_node(
    c: TestClient, token: str, ip: str, site_id: int, cred_id: int | None, **extra: str
) -> int:
    r = c.post(
        "/m/discovery/nodes/new",
        data={
            "csrf_token": token,
            "mgmt_ip": ip,
            "pop": nemo_of(site_id),
            "role": "PE",
            "snmp_credential_id": str(cred_id or ""),
            **extra,
        },
    )
    assert r.status_code == 303, r.text
    drain()
    return _id_after_post(r.headers["location"])


def test_every_lab_vendor_is_identified_from_the_web(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    site = create_site(web, token, f"{PREFIX}Laboratorio")
    for n, (ip, community, expected) in enumerate(LAB_V2C):
        cred = create_credential(
            web, token, f"{PREFIX}perfil-{n}", version="v2c", community=community
        )
        node_id = add_node(web, token, ip, site, cred)
        page = web.get(f"/inventory/nodes/{node_id}").text
        assert "status-ok" in page, f"{ip}: {page[:400]}"
        vendor, family, model, os_name, version = expected
        assert f"<dt>Vendor</dt><dd>{vendor}</dd>" in page, ip
        if family:
            assert family in page, ip
        if model:
            assert f"<dt>Modelo</dt><dd>{model}</dd>" in page, ip
        assert os_name in page, ip
        if version:
            assert version in page, ip
        assert community not in page  # secrets never shown
        assert f"/documents/search?vendor={vendor.split(' ')[0]}" in page  # manuals for this node

    v3 = create_credential(web, token, f"{PREFIX}v3-sha512-aes256", **V3_FIELDS)
    node_id = add_node(web, token, "172.31.10.21", site, v3)
    page = web.get(f"/inventory/nodes/{node_id}").text
    assert "status-ok" in page
    assert "Raisecom" in page
    assert "Última consulta: v3" in page
    nodes = web.get(f"/inventory/nodes?site={site}").text
    assert nodes.count("status-ok") == len(LAB_V2C) + 1


def test_test_credentials_from_the_add_node_form(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.OPERATOR))
    create_site(web, token, f"{PREFIX}Sitio prueba")
    form = web.get("/m/discovery/nodes/new").text
    assert 'hx-post="/m/snmp/test"' in form
    ok = web.post(
        "/m/snmp/test", data={"csrf_token": token, "mgmt_ip": "172.31.10.21", **V3_FIELDS}
    )
    assert "Credenciales OK" in ok.text
    bad = web.post(
        "/m/snmp/test",
        data={
            "csrf_token": token,
            "mgmt_ip": "172.31.10.21",
            **{**V3_FIELDS, "auth_key": "clave-mala-123"},
        },
    )
    assert "auth_failure" in bad.text


def test_migrating_a_site_from_v2c_to_v3_changes_only_the_profile(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    v2c = create_credential(web, token, f"{PREFIX}red-v2c", version="v2c", community="zt-raisecom")
    v3 = create_credential(web, token, f"{PREFIX}red-v3", **V3_FIELDS)
    site = create_site(web, token, f"{PREFIX}Sitio migrado", v2c)

    # The device already speaks only v3; with the site's v2c profile it cannot be reached.
    node_id = add_node(web, token, "172.31.10.21", site, None)
    page = web.get(f"/inventory/nodes/{node_id}").text
    assert "status-unreachable" in page
    assert "heredada del sitio" in page

    # Change ONLY the site's profile, then re-identify: now it is queried with v3.
    create_site(web, token, f"{PREFIX}Sitio migrado", v3, site_id=site)
    r = web.post(f"/m/discovery/nodes/{node_id}/identify", data={"csrf_token": token})
    assert r.status_code == 303
    drain()
    page = web.get(f"/inventory/nodes/{node_id}").text
    assert "status-ok" in page
    assert "Última consulta: v3" in page
    assert "red-v3» (v3, heredada del sitio)" in page


def test_default_profile_and_permissions(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    cred = create_credential(
        web, token, f"{PREFIX}defecto", version="v2c", community="zt-generic", make_default="1"
    )
    site = create_site(web, token, f"{PREFIX}Sitio por defecto")
    node_id = add_node(web, token, "172.31.10.13", site, None)
    assert "perfil por defecto" in web.get(f"/inventory/nodes/{node_id}").text
    # In-use profile cannot be deleted.
    r = web.post(f"/inventory/credentials/{cred}/delete", data={"csrf_token": token})
    assert r.status_code == 400
    assert "en uso" in r.text
    web.cookies.clear()

    viewer = login(web, make_user(settings, UserRole.VIEWER))
    assert web.get("/inventory/credentials").status_code == 403
    assert web.get("/inventory/nodes").status_code == 200
    assert web.get("/m/discovery/nodes/new").status_code == 403
    assert (
        web.post(f"/m/discovery/nodes/{node_id}/identify", data={"csrf_token": viewer}).status_code
        == 403
    )
    web.cookies.clear()
    login(web, make_user(settings, UserRole.OPERATOR))
    assert web.get("/inventory/credentials").status_code == 403  # credentials are admin-only
    assert web.get("/m/discovery/nodes/new").status_code == 200


def test_unreachable_node_is_saved_with_reason(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.OPERATOR))
    web.cookies.clear()
    admin = login(web, make_user(settings, UserRole.ADMIN))
    cred = create_credential(web, admin, f"{PREFIX}nadie", version="v2c", community="zt-nobody")
    site = create_site(web, admin, f"{PREFIX}Sin agente")
    node_id = add_node(web, admin, "172.31.10.99", site, cred)
    page = web.get(f"/inventory/nodes/{node_id}").text
    assert "status-unreachable" in page
    assert "Sin respuesta" in page
    assert token


def test_profiles_api(web: TestClient, settings: Settings) -> None:
    login(web, make_user(settings, UserRole.OPERATOR))
    body = web.get("/api/v1/discovery/profiles").json()
    ids = {p["id"] for p in body["profiles"]}
    assert {"huawei-vrp", "cisco-iosxe", "raisecom-ros", "ericsson-ipos", "generic"} <= ids
    huawei = next(p for p in body["profiles"] if p["id"] == "huawei-vrp")
    assert {"id": "atn", "label": "ATN (acceso)", "validated": False} in huawei["families"]
