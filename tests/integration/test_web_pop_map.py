"""POP map: markers by coordinates (own or inherited from the external graph), POPs without
coordinates listed apart, fallback coordinates copied on sync without replacing an operator's."""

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
from ztnms.core.models import DataSource, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.datasources import service
from ztnms.modules.datasources.sync import sync_source


@pytest.fixture
def web(settings: Settings, lab_neo4j: str) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "datasources"])) as c:
        yield c
    cleanup(settings)


async def _pops(settings: Settings) -> dict[str, int]:
    """ZL010 empty, ZL011 with the operator's own coordinates, ZL001 with coordinates inherited
    from an older source, ZL015 empty, NOGRAFO not in the graph, plus one without a mnemonic."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            ids: dict[str, int] = {}
            for i, code in enumerate(("ZL010", "ZL011", "ZL001", "ZL015", "TNOGRAF")):
                site = await inv.save_site(db, site=None, name=f"{PREFIX}mapa {i}")
                await pops.apply_fields(db, site, nemonico=code)
                ids[code] = site.id
            own = await db.get(Site, ids["ZL011"])
            await pops.apply_fields(db, own, lat=-20.5, lon=-69.5)  # typed by hand
            old = await db.get(Site, ids["ZL001"])
            old.lat, old.lon = -1.0, -1.0
            old.attrs = {**old.attrs, pops.COORDS_SOURCE_KEY: "datasource:otra"}
            await inv.save_site(db, site=None, name=f"{PREFIX}mapa sin nemonico")
            await db.commit()
            return ids
    finally:
        await engine.dispose()


async def _coords(settings: Settings, sid: int) -> tuple[float | None, float | None, str | None]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            s = await db.get(Site, sid)
            assert s is not None
            return s.lat, s.lon, s.attrs.get(pops.COORDS_SOURCE_KEY)
    finally:
        await engine.dispose()


async def _sync(settings: Settings) -> dict[str, object]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            box = service.secret_box(settings.secret_key)
            src = (
                await db.execute(select(DataSource).where(DataSource.name == f"{PREFIX}lab"))
            ).scalar_one()
            out = await sync_source(db, box, src)
            await db.commit()
            return out
    finally:
        await engine.dispose()


def _add_source(web: TestClient, token: str) -> None:
    r = web.post(
        "/m/datasources/",
        data={
            "csrf_token": token, "type": "neo4j", "name": f"{PREFIX}lab", "uri": LAB_NEO4J_URI,
            "username": LAB_NEO4J_USER, "secret": LAB_NEO4J_PASSWORD, "cache_ttl_s": "300",
            "sync_interval_s": "3600", "active": "1",
        },
    )  # fmt: skip
    assert r.status_code == 303, r.text


def test_sync_copies_the_graphs_coordinates_without_replacing_the_operators(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_pops(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add_source(web, token)
    out = run(_sync(settings))
    coords = out["snapshot"]["coords"]  # type: ignore[index]
    assert coords["set"] >= 2  # ZL010 and ZL015 had none
    assert coords["manual"] >= 1  # ZL011 is the operator's
    assert coords["updated"] >= 1  # ZL001 had the ones of an older source
    # lab graph: invented places spread over central Chile (see lab/scripts/seed_neo4j.py)
    lat, lon, src = run(_coords(settings, ids["ZL010"]))
    assert (lat, lon) == (pytest.approx(-34.115), pytest.approx(-70.83))
    assert src == f"datasource:{PREFIX}lab"
    assert run(_coords(settings, ids["ZL011"])) == (-20.5, -69.5, None)  # untouched, still manual
    lat, lon, src = run(_coords(settings, ids["ZL001"]))
    assert (lat, lon) == (pytest.approx(-33.4489), pytest.approx(-70.6693))
    assert src == f"datasource:{PREFIX}lab"
    assert run(_coords(settings, ids["TNOGRAF"])) == (None, None, None)  # not in the graph
    again = run(_sync(settings))["snapshot"]["coords"]  # type: ignore[index]
    assert again["set"] == 0
    assert again["updated"] == 0
    assert again["same"] >= 3

    # the operator moves ZL010 by hand: from now on it is theirs and a sync never touches it
    r = web.post(
        "/inventory/pops",
        data={
            "csrf_token": token, "id": str(ids["ZL010"]), "name": f"{PREFIX}mapa 0",
            "nemonico": "ZL010", "lat": "-10.5", "lon": "-66.5",
        },
    )  # fmt: skip
    assert r.status_code == 303, r.text
    assert run(_coords(settings, ids["ZL010"])) == (-10.5, -66.5, None)
    run(_sync(settings))
    assert run(_coords(settings, ids["ZL010"])) == (-10.5, -66.5, None)


def test_the_map_lists_every_pop_either_as_a_point_or_apart(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_pops(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add_source(web, token)
    run(_sync(settings))
    data = web.get("/inventory/pops/map.json").json()
    mine = {m["nemo"]: m for m in data["markers"] if m["nemo"] in ids}
    assert set(mine) == {"ZL010", "ZL011", "ZL001", "ZL015"}  # the graph gave ZL010/ZL015/ZL001
    assert mine["ZL011"]["from"] is None  # the operator's own
    assert mine["ZL010"]["from"] == f"{PREFIX}lab"  # inherited, and the source is named
    assert mine["ZL010"]["name"] == f"{PREFIX}mapa 0"
    assert (mine["ZL011"]["lat"], mine["ZL011"]["lon"]) == (-20.5, -69.5)
    missing = {m["name"] for m in data["missing"]}
    assert f"{PREFIX}mapa 4" in missing  # TNOGRAF: not in the graph, no coordinates
    assert f"{PREFIX}mapa sin nemonico" in missing  # listed apart, not omitted
    assert data["missing_total"] >= len(
        [m for m in data["missing"] if m["name"].startswith(PREFIX)]
    )
    assert all("internal" not in str(m) for m in data["markers"])  # the internal site is no POP
    # the external topology: places that exist only in the graph, equipment per place and the links
    graph_only = {m["nemo"]: m for m in data["markers"] if not m["local"]}
    assert "ZL003" in graph_only  # not a POP of zt-nms, but part of the transport chain
    assert graph_only["ZL003"]["id"] is None
    assert graph_only["ZL003"]["from"] == f"{PREFIX}lab"
    assert [h["name"] for h in mine["ZL010"]["hosts"]][:2] == ["zl010-er1", "zl010-er2"]
    links = {(ln["a"], ln["b"], tuple(ln["techs"]), ln["kind"]) for ln in data["links"]}
    assert ("ZL010", "ZL011", ("MMOO",), "physical") in links  # both bands of the dual-band link
    assert ("ZL010", "ZL011", ("MMOO_BE",), "physical") in links
    assert ("ZL001", "ZL002", ("FO",), "physical") in links
    assert ("ZL001", "ZL004", ("FO",), "logical") in links
    assert data["links_undrawn"] == 0
    drawn = {m["nemo"] for m in data["markers"]}
    assert all(ln["a"] in drawn and ln["b"] in drawn for ln in data["links"])  # both ends exist
    (src,) = data["graph"]["sources"]
    assert src["source"] == f"{PREFIX}lab"
    assert src["state"] in ("live", "cache")
    assert data["graph"]["notice"] is None
    assert not {m["id"] for m in data["markers"]} & {m["id"] for m in data["missing"]}


def test_the_page_loads_the_vendored_leaflet_and_the_csp_allows_only_the_tile_host(
    web: TestClient, settings: Settings
) -> None:
    login(web, make_user(settings, UserRole.VIEWER, tag="mpvw"))
    r = web.get("/inventory/pops/map")
    assert r.status_code == 200
    for needle in ("/static/vendor/leaflet-1.9.4.min.js", "/static/vendor/leaflet-1.9.4.css",
                   "/static/js/pop_map.js", 'id="pop-map"', "data-tiles=\"https://tile.openstreetmap.org",
                   'id="missing-list"'):  # fmt: skip
        assert needle in r.text, needle
    csp = r.headers["content-security-policy"]
    assert "img-src 'self' data: https://tile.openstreetmap.org;" in csp
    assert "script-src 'self';" in csp
    assert 'href="/inventory/pops/map"' in r.text  # the «Mapa» tab, next to «POPs»
    for path in ("/static/vendor/leaflet-1.9.4.min.js", "/static/vendor/leaflet-1.9.4.css",
                 "/static/js/pop_map.js"):  # fmt: skip
        assert web.get(path).status_code == 200
    js = web.get("/static/js/pop_map.js").text
    assert "innerHTML" not in js  # server text goes in as text, never as HTML
    assert "textContent" in js
    assert "preferCanvas" in js  # thousands of POPs
    assert "L.polyline" in js  # the transport links
    assert "MMOO_BE" in js  # the E band has its own style
    # the tile servers need a Referer, the app's own policy sends none: tiles carry the origin only
    assert 'referrerPolicy: "origin"' in js


def test_without_a_tile_url_there_is_no_base_map_and_no_extra_origin(settings: Settings) -> None:
    cleanup(settings)
    off = settings.model_copy(update={"map_tile_url": ""})
    with client_for(off, load_modules(["about"])) as c:
        login(c, make_user(settings, UserRole.VIEWER, tag="mpof"))
        r = c.get("/inventory/pops/map")
        assert 'data-tiles=""' in r.text
        assert "tile.openstreetmap.org" not in r.headers["content-security-policy"]
    cleanup(settings)


def test_without_a_source_the_map_still_shows_the_pops_and_says_there_is_no_topology(
    settings: Settings,
) -> None:
    cleanup(settings)
    run(_pops(settings))
    with client_for(settings, load_modules(["about", "snmp", "datasources"])) as c:
        login(c, make_user(settings, UserRole.VIEWER, tag="mpns"))
        data = c.get("/inventory/pops/map.json").json()
        assert data["links"] == []
        assert data["graph"]["sources"] == []
        assert not [m for m in data["markers"] if not m["local"]]
        assert any(m["nemo"] == "ZL011" for m in data["markers"])  # the POPs are still there
    cleanup(settings)


def test_with_the_source_down_the_last_topology_is_drawn_and_marked_stale(
    web: TestClient, settings: Settings
) -> None:
    run(_pops(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add_source(web, token)
    assert web.get("/inventory/pops/map.json").json()["links"]  # live: stored
    run(_break_source(settings))
    data = web.get("/inventory/pops/map.json").json()
    assert data["links"]  # the stored topology is still drawn
    (src,) = data["graph"]["sources"]
    assert src["state"] == "stale"
    assert src["age_s"] is not None
    assert src["error"]


async def _break_source(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            src = (
                await db.execute(select(DataSource).where(DataSource.name == f"{PREFIX}lab"))
            ).scalar_one()
            src.uri, src.cache_ttl_s = "bolt://127.0.0.1:1", 0
            await db.commit()
    finally:
        await engine.dispose()


def test_two_sources_of_the_same_graph_do_not_draw_a_link_twice(
    web: TestClient, settings: Settings
) -> None:
    run(_pops(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add_source(web, token)
    one = web.get("/inventory/pops/map.json").json()
    r = web.post(
        "/m/datasources/",
        data={
            "csrf_token": token, "type": "neo4j", "name": f"{PREFIX}lab2", "uri": LAB_NEO4J_URI,
            "username": LAB_NEO4J_USER, "secret": LAB_NEO4J_PASSWORD, "cache_ttl_s": "300",
            "sync_interval_s": "3600", "active": "1",
        },
    )  # fmt: skip
    assert r.status_code == 303
    two = web.get("/inventory/pops/map.json").json()
    assert len(two["graph"]["sources"]) == 2
    assert len(two["links"]) == len(one["links"])  # the same graph twice draws the same links
    assert len([m for m in two["markers"] if m["nemo"] == "ZL003"]) == 1  # and one place


def test_the_site_type_reaches_the_map_as_the_ring_of_the_point(
    web: TestClient, settings: Settings
) -> None:
    run(_pops(settings))

    async def tag() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                site = await pops.by_nemonico(db, "ZL011")
                assert site is not None
                await pops.apply_fields(db, site, tipo="RE")
                await db.commit()
        finally:
            await engine.dispose()

    run(tag())
    login(web, make_user(settings, UserRole.VIEWER, tag="mptp"))
    data = web.get("/inventory/pops/map.json").json()
    zl011 = next(m for m in data["markers"] if m["nemo"] == "ZL011")
    assert (zl011["tipo"], zl011["tipo_label"]) == ("RE", "Radio Estación (R/E)")
    assert {"code": "RE", "label": "Radio Estación (R/E)"} in data["types"]
    # only the site types are offered now (no equipment roles)
    assert not {t["code"] for t in data["types"]} & {"ACCESO", "AGREGACION", "RAN-4G", "TRANSPORTE"}
    js = web.get("/static/js/pop_map.js").text
    assert "TIPO" in js
    assert "DATACENTER" in js
    assert 'id="map-types"' in web.get("/inventory/pops/map").text
