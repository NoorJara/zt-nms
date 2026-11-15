"""Inventory export (ADR-023): CSV per table and one Excel workbook, honouring the list filters."""

import csv
import io
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from tests.integration.test_web_discovery import add_node, create_credential, create_site
from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user
from ztnms.core.config import Settings
from ztnms.core.export import safe
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
        yield c
    cleanup(settings)


def _csv(body: bytes) -> list[list[str]]:
    assert body.startswith(b"\xef\xbb\xbf")
    return list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))


def test_export_csv_and_excel_with_filters(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    atn = create_credential(web, token, f"{PREFIX}x-atn", version="v2c", community="zt-huawei")
    gen = create_credential(web, token, f"{PREFIX}x-gen", version="v2c", community="zt-generic")
    site_a = create_site(web, token, f"{PREFIX}Export A")
    site_b = create_site(web, token, f"{PREFIX}Export B")
    add_node(web, token, "172.31.10.22", site_a, atn)
    add_node(web, token, "172.31.10.13", site_b, gen)
    web.cookies.clear()
    login(web, make_user(settings, UserRole.VIEWER))  # read-only users can export

    r = web.get(f"/inventory/export.csv?what=nodes&site={site_a}")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    rows = _csv(r.content)
    assert rows[0][:6] == ["IP", "Nombre", "sysName", "Sitio", "Rol", "Vendor"]
    assert [row[0] for row in rows[1:]] == ["172.31.10.22"]
    assert rows[1][rows[0].index("Vendor")] == "Huawei"

    ifaces = _csv(web.get(f"/inventory/export.csv?what=interfaces&site={site_a}").content)
    names = {row[3] for row in ifaces[1:]}
    assert {"GigabitEthernet0/2/0", "Eth-Trunk1", "LoopBack0"} <= names
    ge0 = next(row for row in ifaces[1:] if row[3] == "GigabitEthernet0/2/0")
    assert ge0[ifaces[0].index("Oper")] == "up"
    assert ge0[ifaces[0].index("Vecino LLDP")] == "sí"

    comps = _csv(web.get("/inventory/export.csv?what=components&vendor=huawei").content)
    kinds = {row[3] for row in comps[1:] if row[0] == "172.31.10.22"}
    assert {"entity", "optic", "bgp_peer", "pseudowire", "vrf"} <= kinds
    assert all(row[0] != "172.31.10.13" for row in comps[1:])  # vendor filter

    sites = _csv(web.get(f"/inventory/export.csv?what=sites&site={site_b}").content)
    assert sites[0][:3] == ["POP", "Nombre del POP", "Tipo"]  # headers the import recognises
    assert sites[0][6:] == ["Latitud", "Longitud", "Nodos"]
    assert sites[1][1] == f"{PREFIX}Export B"
    assert sites[1][8] == "1"
    assert web.get("/inventory/export.csv?what=secretos").status_code == 400

    r = web.get(f"/inventory/export.xlsx?site={site_a}")
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content), read_only=True)
    assert wb.sheetnames == ["Nodos", "Sitios", "Componentes", "Interfaces"]
    node_rows = list(wb["Nodos"].iter_rows(values_only=True))
    assert node_rows[0][0] == "IP"
    assert [row[0] for row in node_rows[1:]] == ["172.31.10.22"]
    assert wb["Interfaces"].max_row >= 9

    page = web.get(f"/inventory/nodes?site={site_a}&vendor=Huawei").text
    assert f"/inventory/export.xlsx?site={site_a}&amp;vendor=Huawei" in page or (
        f"/inventory/export.xlsx?site={site_a}&vendor=Huawei" in page
    )
    assert "172.31.10.13" not in page


def test_formula_cells_are_neutralised() -> None:
    assert safe("=cmd|' /C calc'!A0") == "'=cmd|' /C calc'!A0"
    assert safe("@SUM(1)") == "'@SUM(1)"
    assert safe("GigabitEthernet0/0/1") == "GigabitEthernet0/0/1"
    assert safe(-5) == -5
