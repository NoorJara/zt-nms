"""A second source of the transport layer needs no change in POP, Node or the views: it registers a
source type with a transport adapter and everything (POP section, node section, map, coordinate
fallback) works from it. Proved here with a fake source type."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import DataSource, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.datasources import registry, service, sync, transport
from ztnms.modules.datasources.registry import SourceType, TestOutcome


class FakeTransport:
    """A transport source that is not Neo4j: canned answers in the shapes the contract describes."""

    async def pop(self, source: Any, secret: Any, nemo: str) -> dict[str, Any]:
        if nemo != "TPL001":
            return {"found": False, "nemo": nemo}
        return {
            "found": True, "nemo": nemo,
            "site": {"nemo": nemo, "name": "Sitio del otro sistema", "region": None, "comuna": None,
                     "lat": -31.5, "lon": -71.5, "status": None},
            "hosts": [{"name": "otro-1", "ip": None, "brand": "ACME", "model": "X1", "tech": "FO",
                       "kind": None, "is_agg": False, "family": "fibre"}],
            "links": [],
        }  # fmt: skip

    async def node(self, source: Any, secret: Any, ip: Any, names: Any) -> dict[str, Any]:
        return {"found": False}

    async def overview(self, source: Any, secret: Any) -> dict[str, Any]:
        place = {"nemo": "TPL001", "name": "Sitio del otro sistema", "region": None, "comuna": None,
                 "status": None, "lat": -31.5, "lon": -71.5, "hosts": []}  # fmt: skip
        other = {**place, "nemo": "TPL002", "name": "Otro", "lat": -32.0, "lon": -71.0}
        link = {"a": "TPL001", "b": "TPL002", "kind": "physical", "techs": ["FO"],
                "link_types": ["FO"], "links": [], "count": 1}  # fmt: skip
        return {"places": [place, other], "links": [link]}

    async def path(self, source: Any, secret: Any, **kw: Any) -> dict[str, Any]:
        return {"found": False, "hops": 0, "hosts": [], "links": [], "sites": []}


async def _fake_test(source: Any, secret: Any) -> TestOutcome:
    return TestOutcome(True, version="fake-1", counts={"site": 2})


def _fake_type() -> SourceType:
    return SourceType(
        key="fake", label="Otro sistema", uri_hint="https://x", default_schema=dict,
        validate_schema=lambda raw: raw, validate_uri=lambda uri: uri, test=_fake_test,
        transport=FakeTransport(),
    )  # fmt: skip


@pytest.fixture
def web(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setitem(registry._BUILDERS, "fake", _fake_type)
    monkeypatch.setitem(
        registry._BUILDERS,
        "notransport",
        lambda: SourceType(
            "notransport", "Sin transporte", "", dict, lambda r: r, lambda u: u, _fake_test
        ),
    )
    cleanup(settings)
    run(_wipe(settings))
    with client_for(settings, load_modules(["about", "snmp", "datasources"])) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.like("TPL%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.like("TPL%")))
            await db.execute(delete(DataSource).where(DataSource.name.like(f"{PREFIX}%")))
            await db.commit()
    finally:
        await engine.dispose()


async def _setup(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            box = service.secret_box(settings.secret_key)
            for stype, name in (("fake", f"{PREFIX}otro"), ("notransport", f"{PREFIX}sin")):
                await service.save(
                    db,
                    box,
                    service.SourceInput(stype, name, "https://x", None, None, "", 300, 3600, True),
                )
            site = await inv.save_site(db, site=None, name=f"{PREFIX}tpl")
            await pops.apply_fields(db, site, nemonico="TPL001")
            await db.commit()
            return site.id
    finally:
        await engine.dispose()


def test_a_source_of_another_type_feeds_the_transport_layer(
    web: TestClient, settings: Settings
) -> None:
    run(_setup(settings))
    login(web, make_user(settings, UserRole.ADMIN))
    # the POP section and the REST come from the other system; the type without transport is ignored
    frag = web.get("/m/datasources/fragments/pop/TPL001").text
    assert "Sitio del otro sistema" in frag
    assert "otro-1" in frag
    assert f"{PREFIX}sin" not in frag
    body = web.get("/api/v1/pops/TPL001/transport").json()
    assert [s["source"] for s in body["sources"]] == [f"{PREFIX}otro"]
    assert body["sources"][0]["type"] == "fake"
    assert body["sources"][0]["hosts"][0]["brand"] == "ACME"
    # the map draws its places and links, with no Neo4j involved
    data = web.get("/inventory/pops/map.json").json()
    nemos = {m["nemo"] for m in data["markers"]}
    assert {"TPL001", "TPL002"} <= nemos
    assert any(ln["a"] == "TPL001" and ln["b"] == "TPL002" for ln in data["links"])
    assert [s["source"] for s in data["graph"]["sources"]] == [f"{PREFIX}otro"]


def test_the_coordinate_fallback_works_for_any_source(web: TestClient, settings: Settings) -> None:
    sid = run(_setup(settings))

    async def go() -> tuple[object, ...]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                box = service.secret_box(settings.secret_key)
                src = (
                    await db.execute(select(DataSource).where(DataSource.name == f"{PREFIX}otro"))
                ).scalar_one()
                out = await sync.sync_source(db, box, src)
                await db.commit()
                site = await db.get(Site, sid)
                assert site is not None
                return out["ok"], site.lat, site.lon, site.attrs.get(pops.COORDS_SOURCE_KEY)
        finally:
            await engine.dispose()

    ok, lat, lon, source = run(go())
    assert ok is True
    assert (lat, lon) == (-31.5, -71.5)  # copied from the other system, like from Neo4j
    assert source == f"datasource:{PREFIX}otro"


def test_the_transport_layer_never_assumes_neo4j() -> None:
    import inspect

    code = inspect.getsource(transport)
    assert "neo4j" not in code.lower()  # the views only talk to the adapter of the source's type
