"""M8/ADR-037: POPs (sites identified by a unique mnemonic): rules, API, alias, UI, nodes."""

import pytest
from sqlalchemy import delete, select, text

from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
P = "TPX"  # mnemonics of these tests start with this; nodes use 198.18.77.0/24 (synthetic)


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.like(f"{P}%") | Site.name.like("tpx-%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(
                delete(Site).where(Site.nemonico.like(f"{P}%") | Site.name.like("tpx-%"))
            )
            await db.execute(text("DELETE FROM pop_type WHERE code LIKE 'TPX%'"))
            await db.execute(text("DELETE FROM snmp_credential WHERE name LIKE 'v2c-198.18.77.%'"))
            await db.commit()
    finally:
        await engine.dispose()


def test_nemonico_rules() -> None:
    assert pops.normalize_nemonico(" zm 982 ") == "ZM-982"
    assert pops.normalize_nemonico("***") is None
    assert pops.validate_nemonico("ZZ901") == "ZZ901"
    assert pops.validate_nemonico("zz901") == "ZZ901"  # case only: accepted
    assert pops.validate_nemonico("") is None
    for bad in ("ZM 982", "ÑANDU", "A" * 21, "ZM/982", "***"):
        with pytest.raises(pops.PopError):
            pops.validate_nemonico(bad)
    pops.validate_coords(-33.4, -70.6)
    for lat, lon in ((91, 0), (-91, 0), (0, 181), (0, -181), (10.0, None)):
        with pytest.raises(pops.PopError):
            pops.validate_coords(lat, lon)


def test_pop_api_crud_alias_permissions_and_ui(settings: Settings) -> None:
    run(_wipe(settings))
    operator = make_user(settings, UserRole.OPERATOR, tag="popop")
    viewer = make_user(settings, UserRole.VIEWER, tag="popvw")
    admin = make_user(settings, UserRole.ADMIN, tag="popad")
    try:
        with client_for(settings, MODULES) as c:
            assert c.get("/api/v1/pops").status_code in (401, 303)  # anonymous
            csrf = login(c, operator)
            h = {"X-CSRF-Token": csrf}
            made = c.post(
                "/api/v1/pops",
                headers=h,
                json={
                    "nemonico": "tpx001",
                    "name": "tpx-Concordia",
                    "tipo": "POP",
                    "region": "RM",
                    "comuna": "Concordia",
                    "direccion": "Calle 1 #23",
                    "lat": -33.45,
                    "lon": -70.66,
                },
            )
            assert made.status_code == 201, made.text
            assert made.json()["nemonico"] == "TPX001"
            # validation and uniqueness
            for body, status in (
                ({"nemonico": "TPX001"}, 422),  # duplicate
                ({"nemonico": "bad code"}, 422),
                ({"nemonico": "TPX002", "tipo": "NOPE"}, 422),
                ({"nemonico": "TPX002", "lat": 95, "lon": 0}, 422),
                ({"nemonico": "TPX002", "lat": 10}, 422),  # lat without lon
                ({}, 422),  # a mnemonic is required
            ):
                r = c.post("/api/v1/pops", headers=h, json=body)
                assert r.status_code == status, (body, r.text)
            assert c.post("/api/v1/pops", json={"nemonico": "TPX003"}).status_code == 403  # no CSRF
            got = c.get("/api/v1/pops/tpx001").json()  # case-insensitive lookup
            assert (got["tipo"], got["comuna"], got["nodes"]) == ("POP", "Concordia", 0)
            assert c.get("/api/v1/pops/NOPE999").status_code == 404
            # the old name of the API keeps working
            assert c.get("/api/v1/sites/TPX001").json()["nemonico"] == "TPX001"
            assert any(
                i["nemonico"] == "TPX001" for i in c.get("/api/v1/sites?q=TPX").json()["items"]
            )
            listing = c.get("/api/v1/pops", params={"q": "concordia", "per_page": 1}).json()
            assert listing["total"] >= 1
            assert len(listing["items"]) == 1
            upd = c.put(
                "/api/v1/pops/TPX001",
                headers=h,
                json={"comuna": "Nueva", "tipo": "NOC", "lat": None, "lon": None},
            )
            assert upd.status_code == 200, upd.text
            assert (upd.json()["comuna"], upd.json()["tipo"], upd.json()["lat"]) == (
                "Nueva",
                "NOC",
                None,
            )
            assert upd.json()["region"] == "RM"  # fields not sent are untouched
            dup = c.post("/api/v1/pops", headers=h, json={"nemonico": "TPX004"})
            assert dup.status_code == 201
            clash = c.put("/api/v1/pops/TPX004", headers=h, json={"nemonico": "TPX001"})
            assert clash.status_code == 422
            # editable list of types
            assert (
                c.post("/api/v1/pops/types", headers=h, json={"code": "tpx-type"}).status_code
                == 201
            )
            assert "TPX-TYPE" in [t["code"] for t in c.get("/api/v1/pops/types").json()]
            c.put("/api/v1/pops/TPX004", headers=h, json={"tipo": "TPX-TYPE"})
            assert c.delete("/api/v1/pops/types/TPX-TYPE", headers=h).status_code == 409  # in use
            c.put("/api/v1/pops/TPX004", headers=h, json={"tipo": None})
            assert c.delete("/api/v1/pops/types/TPX-TYPE", headers=h).status_code == 204
            # the web page and the legacy path
            page = c.get("/inventory/pops")
            assert page.status_code == 200
            assert "TPX001" in page.text
            assert "Nemónico" in page.text
            assert ">POPs<" not in c.get("/").text  # no longer a menu entry (ADR-063)
            assert c.get("/inventory/pops").status_code == 200
            form = c.post(
                "/inventory/pops",
                data={
                    "csrf_token": csrf_from(page.text),
                    "nemonico": "tpx005",
                    "tipo": "DATACENTER",
                    "lat": "-33,4",
                    "lon": "-70.6",
                },
            )
            assert form.status_code == 303
            bad = c.post(
                "/inventory/pops", data={"csrf_token": csrf_from(page.text), "nemonico": "x y"}
            )
            assert bad.status_code == 400
            assert c.get("/api/v1/pops/TPX005").json()["lat"] == -33.4  # decimal comma accepted
            # a POP with nodes cannot be deleted; an empty one can
            ndata = {
                "csrf_token": csrf_from(c.get("/m/discovery/nodes/new").text),
                "mgmt_ip": "198.18.77.10",
                "pop": "TPX001",
                "role": "PE",
                "community": "synthetic-not-a-secret",
            }
            # A2-01: typing only a community creates a reusable SNMP profile: administrator only
            refused = c.post("/m/discovery/nodes/new", data=ndata)
            assert refused.status_code == 403, refused.text
            assert run(_credential_count(settings)) == 0
            assert run(_node_count(settings, "198.18.77.10")) == 0
            ndata.pop("community")  # an operator adds the node with no new profile
            n = c.post("/m/discovery/nodes/new", data=ndata)
            assert n.status_code == 303, n.text
            assert c.get("/api/v1/pops/TPX001").json()["nodes"] == 1
            assert c.delete("/api/v1/pops/TPX001", headers=h).status_code == 403  # operator
            # A8-04: deleting a POP is reserved to the administrator, also in the API and its alias
            assert c.delete("/api/v1/pops/TPX004", headers=h).status_code == 403
            assert c.delete("/api/v1/sites/TPX004", headers=h).status_code == 403
            assert c.get("/api/v1/pops/TPX004").status_code == 200  # still there
            c.cookies.clear()
            h_admin = {"X-CSRF-Token": login(c, admin)}
            assert c.delete("/api/v1/pops/TPX001", headers=h_admin).status_code == 409  # has nodes
            assert c.delete("/api/v1/pops/TPX004", headers=h_admin).status_code == 204
            c.cookies.clear()
            h = {"X-CSRF-Token": login(c, operator)}
            ndata["csrf_token"] = csrf_from(c.get("/m/discovery/nodes/new").text)
            # unknown POP: refused unless created inline
            ndata.update(mgmt_ip="198.18.77.11", pop="TPX006")
            # a POP that does not exist is created with the node (no checkbox, no error)
            ndata.update(pop_name="tpx-inline", pop_tipo="RE")
            assert c.post("/m/discovery/nodes/new", data=ndata).status_code == 303
            assert c.get("/api/v1/pops/TPX006").json()["tipo"] == "RE"
            # node list: the mnemonic is shown and "sin POP" finds the nodes of a site without one
            lst = c.get("/inventory/nodes")
            assert "<strong>TPX001</strong>" in lst.text
            run(_node_without_pop(settings))
            assert "198.18.77.99" in c.get("/inventory/nodes", params={"nopop": "1"}).text
            assert "198.18.77.10" not in c.get("/inventory/nodes", params={"nopop": "1"}).text
            assert "198.18.77.99" in c.get("/inventory/nodes").text  # never hidden

            c.cookies.clear()
            csrf_v = login(c, viewer)
            assert c.get("/api/v1/pops/TPX001").status_code == 200  # viewers read
            denied = c.post(
                "/api/v1/pops", headers={"X-CSRF-Token": csrf_v}, json={"nemonico": "TPX009"}
            )
            assert denied.status_code == 403
    finally:
        cleanup(settings)
        run(_wipe(settings))


async def _credential_count(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                text("SELECT count(*) FROM snmp_credential WHERE name LIKE 'v2c-198.18.77.%'")
            )
            return int(rows.scalar_one())
    finally:
        await engine.dispose()


async def _node_count(settings: Settings, ip: str) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                text("SELECT count(*) FROM node WHERE mgmt_ip = :ip"), {"ip": ip}
            )
            return int(rows.scalar_one())
    finally:
        await engine.dispose()


async def _node_without_pop(settings: Settings) -> None:
    from ztnms.core import inventory as inv

    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name="tpx-nopop")  # no mnemonic
            await inv.create_node(
                db,
                mgmt_ip="198.18.77.99",
                site_id=site.id,
                role=inv.NodeRole.OTHER,
                snmp_credential_id=None,
            )
            await db.commit()
    finally:
        await engine.dispose()
