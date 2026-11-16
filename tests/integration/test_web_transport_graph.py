"""M12 / Part 4 (ADR-045): the «Transporte (grafo externo)» section of the POP page, «En el grafo
externo» of the node page, and their REST, against the FICTITIOUS lab graph. A source that is not
configured or does not answer never breaks a page: it shows a notice (and the last data, if any)."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.conftest import LAB_NEO4J_PASSWORD, LAB_NEO4J_URI, LAB_NEO4J_USER
from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import DataSource, DataSourceCache, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

DEAD = "bolt://127.0.0.1:1"


@pytest.fixture
def web(settings: Settings, lab_neo4j: str) -> Iterator[TestClient]:
    cleanup(settings)
    mods = ["about", "snmp", "discovery", "cli", "topology", "validators", "datasources"]
    with client_for(settings, load_modules(mods)) as c:
        yield c
    cleanup(settings)


async def _seed(settings: Settings) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            ids: dict[str, int] = {}
            for code, name in (("ZL010", "a"), ("ZL011", "b"), ("ZL001", "c"), ("ZL004", "d"),
                               ("ZL015", "e")):  # fmt: skip
                site = await inv.save_site(db, site=None, name=f"{PREFIX}tg {name}")
                await pops.apply_fields(db, site, nemonico=code)
                ids[code] = site.id
            nodes = (
                ("er", "172.31.10.23", "ZL011", None),  # matches zl011-er1 by IP
                ("byname", "198.18.201.1", "ZL010", "ZL010-ER1"),  # only the name matches
                ("none", "198.18.201.2", "ZL015", None),  # nothing matches
            )
            for key, ip, code, sys_name in nodes:
                node = await inv.create_node(
                    db, mgmt_ip=ip, site_id=ids[code], role=inv.NodeRole.OTHER,
                    snmp_credential_id=None,
                )  # fmt: skip
                node.sys_name = sys_name
                ids[key] = node.id
            await db.commit()
            return ids
    finally:
        await engine.dispose()


async def _set_source(settings: Settings, *, uri: str | None = None, ttl: int | None = None,
                      active: bool | None = None) -> None:  # fmt: skip
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            src = (
                await db.execute(select(DataSource).where(DataSource.name == f"{PREFIX}lab"))
            ).scalar_one()
            if uri is not None:
                src.uri = uri
            if ttl is not None:
                src.cache_ttl_s = ttl
            if active is not None:
                src.active = active
            await db.commit()
    finally:
        await engine.dispose()


def _add_lab_source(web: TestClient, token: str) -> None:
    r = web.post(
        "/m/datasources/",
        data={
            "csrf_token": token, "type": "neo4j", "name": f"{PREFIX}lab", "uri": LAB_NEO4J_URI,
            "username": LAB_NEO4J_USER, "secret": LAB_NEO4J_PASSWORD, "cache_ttl_s": "300",
            "sync_interval_s": "3600", "active": "1",
        },
    )  # fmt: skip
    assert r.status_code == 303, r.text


def test_without_sources_every_page_works_and_says_so(web: TestClient, settings: Settings) -> None:
    ids = run(_seed(settings))
    admin = make_user(settings, UserRole.ADMIN)
    login(web, admin)
    page = web.get(f"/inventory/pops/{ids['ZL010']}")
    assert page.status_code == 200  # the POP page itself is untouched
    assert "/m/datasources/fragments/pop/ZL010" in page.text
    frag = web.get("/m/datasources/fragments/pop/ZL010")
    assert frag.status_code == 200
    assert "No hay fuentes de datos activas" in frag.text
    node = web.get(f"/inventory/nodes/{ids['er']}")
    assert node.status_code == 200
    assert f"/m/datasources/fragments/node/{ids['er']}" in node.text
    assert (
        "No hay fuentes de datos activas"
        in web.get(f"/m/datasources/fragments/node/{ids['er']}").text
    )
    api = web.get("/api/v1/pops/ZL010/transport")
    assert api.status_code == 200
    assert api.json()["sources"] == []
    assert api.json()["notice"]
    assert web.get(f"/api/v1/nodes/{ids['er']}/graph").json()["sources"] == []
    assert web.get("/api/v1/pops/NOEXISTE/transport").status_code == 404
    assert web.get("/api/v1/nodes/999999/graph").status_code == 404


def test_the_pop_section_shows_equipment_links_and_the_path(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_seed(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add_lab_source(web, token)

    frag = web.get("/m/datasources/fragments/pop/ZL010").text
    assert "Transporte (grafo externo)" in frag
    assert "Lugar ficticio 10" in frag
    for host in ("zl010-er1", "zl010-er2", "zl010-ran1"):
        assert host in frag
    assert "MINI-LINK 6352" in frag
    assert "Microondas banda E" in frag  # MMOO_BE is shown as what it is
    assert "Físico" in frag  # each link says physical or logical
    assert "zl009-er1" in frag
    assert "consultada ahora" in frag
    assert (
        "consultada ahora" not in web.get("/m/datasources/fragments/pop/ZL010").text
    )  # now cached
    # a path to another place: physical by default, logical on request
    phys = web.get("/m/datasources/fragments/pop/ZL001", params={"to": "ZL004"}).text
    assert "2 saltos" in phys
    assert "solo enlaces físicos" in phys
    both = web.get(
        "/m/datasources/fragments/pop/ZL001", params={"to": "zl004", "logical": "1"}
    ).text
    assert "1 salto" in both
    assert "Lógico" in both
    none = web.get("/m/datasources/fragments/pop/ZL001", params={"to": "ZL015"}).text
    assert "No hay camino" in none
    # the hop cap is honoured, and junk in it is not an error
    far = web.get("/m/datasources/fragments/pop/ZL001", params={"to": "ZL014", "hops": "3"}).text
    assert "No hay camino" in far
    assert web.get("/m/datasources/fragments/pop/ZL001", params={"hops": "x"}).status_code in (
        200,
        422,
    )
    # a POP that is in zt-nms but not in the graph
    assert "no existe como lugar" in web.get("/m/datasources/fragments/pop/ZL999").text
    # the POP page loads the section
    assert "fragments/pop/ZL010" in web.get(f"/inventory/pops/{ids['ZL010']}").text


def test_the_node_section_crosses_by_ip_then_by_name(web: TestClient, settings: Settings) -> None:
    ids = run(_seed(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add_lab_source(web, token)
    er = web.get(f"/m/datasources/fragments/node/{ids['er']}").text
    assert "En el grafo externo" in er
    assert "zl011-er1" in er
    assert "cruzado por ip" in er
    assert "svc-003" in er  # its service, with the route
    assert "dual_band_extension" in er
    assert "MINI-LINK RAU 2" in er  # its radios
    by_name = web.get(f"/m/datasources/fragments/node/{ids['byname']}").text
    assert "zl010-er1" in by_name
    assert "cruzado por nombre" in by_name
    nothing = web.get(f"/m/datasources/fragments/node/{ids['none']}").text
    assert "no se encontró en el grafo" in nothing


def test_the_rest_of_pops_and_nodes(web: TestClient, settings: Settings) -> None:
    ids = run(_seed(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add_lab_source(web, token)
    body = web.get("/api/v1/pops/ZL010/transport").json()
    (src,) = body["sources"]
    assert src["state"] == "live"
    assert src["found"] is True
    assert src["site"]["name"] == "Lugar ficticio 10"
    assert [h["name"] for h in src["hosts"]][:2] == ["zl010-er1", "zl010-er2"]
    link = next(ln for ln in src["links"] if "MMOO_BE" in ln["techs"])
    assert link["kind"] == "physical"
    assert link["link_types"] == ["RADIO"]
    path = web.get("/api/v1/pops/ZL001/transport", params={"to": "ZL004"}).json()
    assert path["sources"][0]["path"]["sites"] == ["ZL001", "ZL002", "ZL004"]
    assert path["sources"][0]["path"]["include_logical"] is False
    logical = web.get(
        "/api/v1/pops/ZL001/transport", params={"to": "ZL004", "include_logical": "true"}
    ).json()
    assert logical["sources"][0]["path"]["sites"] == ["ZL001", "ZL004"]
    node = web.get(f"/api/v1/nodes/{ids['er']}/graph").json()
    (n,) = node["sources"]
    assert n["found"] is True
    assert n["match"] == "ip"
    assert n["host"]["name"] == "zl011-er1"
    assert n["links"]
    assert [s["uid"] for s in n["services"]] == ["svc-003"]
    health = web.get("/api/v1/datasources/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["sources"][0]["status"] == "ok"


def test_with_the_source_down_the_last_data_is_shown_with_its_age(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_seed(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add_lab_source(web, token)
    assert "zl010-er1" in web.get("/m/datasources/fragments/pop/ZL010").text  # stored now
    assert "zl011-er1" in web.get(f"/m/datasources/fragments/node/{ids['er']}").text
    run(_set_source(settings, uri=DEAD, ttl=0))
    page = web.get(f"/inventory/pops/{ids['ZL010']}")
    assert page.status_code == 200  # the page does not depend on the source
    frag = web.get("/m/datasources/fragments/pop/ZL010")
    assert frag.status_code == 200
    assert "la fuente no responde" in frag.text
    assert "zl010-er1" in frag.text  # the stored data is still shown
    assert re.search(r"hace \d+ s", frag.text)
    node = web.get(f"/m/datasources/fragments/node/{ids['er']}")
    assert "la fuente no responde" in node.text
    assert "zl011-er1" in node.text
    assert web.get(f"/inventory/nodes/{ids['er']}").status_code == 200
    api = web.get("/api/v1/pops/ZL010/transport").json()["sources"][0]
    assert api["state"] == "stale"
    assert api["age_s"] is not None
    assert api["hosts"]
    assert LAB_NEO4J_PASSWORD not in str(api)
    # a POP that was never stored: a notice, never a server error
    nothing = web.get("/m/datasources/fragments/pop/ZL004")
    assert nothing.status_code == 200
    assert "sin respuesta y sin datos guardados" in nothing.text
    assert web.get("/api/v1/pops/ZL004/transport").status_code == 200
    health = web.get("/api/v1/datasources/health")
    assert health.status_code == 503
    assert health.json()["status"] == "degraded"


def test_a_deactivated_source_is_not_used_and_viewers_can_read(
    web: TestClient, settings: Settings
) -> None:
    run(_seed(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add_lab_source(web, token)
    run(_set_source(settings, active=False))
    assert "No hay fuentes de datos activas" in web.get("/m/datasources/fragments/pop/ZL010").text
    run(_set_source(settings, active=True))
    web.post("/logout", data={"csrf_token": token})
    login(web, make_user(settings, UserRole.VIEWER, tag="tgvw"))
    assert "zl010-er1" in web.get("/m/datasources/fragments/pop/ZL010").text
    assert web.get("/api/v1/pops/ZL010/transport").status_code == 200
    assert web.get("/m/datasources/").status_code == 403  # managing is for admins


def test_the_cache_rows_are_removed_with_their_source(web: TestClient, settings: Settings) -> None:
    run(_seed(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add_lab_source(web, token)
    web.get("/m/datasources/fragments/pop/ZL010")

    async def count() -> tuple[int, int]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                src = (
                    await db.execute(select(DataSource).where(DataSource.name == f"{PREFIX}lab"))
                ).scalar_one_or_none()
                rows = (await db.execute(select(DataSourceCache.key))).all()
                sites = (
                    await db.execute(select(Site.id).where(Site.name.like(f"{PREFIX}%")))
                ).all()
                return (0 if src is None else len(rows)), len(sites)
        finally:
            await engine.dispose()

    assert run(count())[0] >= 1
    src_id = run(_source_id(settings))
    assert (
        web.post(f"/m/datasources/{src_id}/delete", data={"csrf_token": token}).status_code == 303
    )
    assert run(count())[0] == 0  # ON DELETE CASCADE


async def _source_id(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (
                await db.execute(select(DataSource.id).where(DataSource.name == f"{PREFIX}lab"))
            ).scalar_one()
    finally:
        await engine.dispose()


async def _set_status(settings: Settings, node_id: int, status: str) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            from ztnms.core.models import Node

            node = await db.get(Node, node_id)
            assert node is not None
            node.mon_status = status
            await db.commit()
    finally:
        await engine.dispose()


def test_each_host_says_how_zt_nms_monitors_it(web: TestClient, settings: Settings) -> None:
    """D2: the equipment of the graph is crossed with zt-nms's own nodes (IP first, then a unique
    name); a host that is not a node says so, never shown as healthy."""
    ids = run(_seed(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add_lab_source(web, token)
    run(_set_status(settings, ids["byname"], "down"))  # matches zl010-er1 by name
    run(_set_status(settings, ids["er"], "up"))  # matches zl011-er1 by IP
    frag = web.get("/m/datasources/fragments/pop/ZL010").text
    assert "Estado en zt-nms" in frag
    assert 'lv-down" title="Nodo de zt-nms (coincide por nombre)">DOWN' in frag
    assert f'href="/inventory/nodes/{ids["byname"]}"' in frag
    assert "no está en zt-nms" in frag  # zl010-er2 and zl010-ran1 are not nodes
    ok = web.get("/m/datasources/fragments/pop/ZL011").text
    assert 'lv-ok" title="Nodo de zt-nms (coincide por ip)">UP' in ok
    # the hosts of a path carry it too
    path = web.get("/m/datasources/fragments/pop/ZL001", params={"to": "ZL004"}).text
    assert "no está en zt-nms" in path
    # REST
    hosts = {
        h["name"]: h["monitoring"]
        for h in web.get("/api/v1/pops/ZL010/transport").json()["sources"][0]["hosts"]
    }
    assert hosts["zl010-er1"]["status"] == "down"
    assert hosts["zl010-er1"]["matched_by"] == "nombre"
    assert hosts["zl010-er2"] == {
        "known": False, "node_id": None, "status": None, "alerts": 0, "matched_by": None,
    }  # fmt: skip
