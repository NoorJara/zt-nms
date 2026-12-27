"""M5b/E4+E6: the network graph, end to end with the lab: LLDP is learned BY CLI from zt-lab-cli
(never SNMP), stored, and drawn as Cytoscape JSON; filters, detail panels and XSS safety."""

import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration import cli_lab
from tests.integration.webtools import client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import LldpNeighbor, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.cli import service
from ztnms.modules.topology import graph, lldp

MODULES = load_modules(["about", "snmp", "discovery", "cli", "topology", "validators"])


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)
    async with f() as db:
        await cli_lab.clean(db)
    service.reset_limits()
    yield f
    async with f() as db:
        await cli_lab.clean(db)


async def _learn(
    fac: async_sessionmaker[AsyncSession], settings: Settings, method: str = "ssh"
) -> dict[str, int]:
    ids = await cli_lab.lab_nodes(fac, settings, method=method)
    for node_id in ids.values():
        await lldp.collect_node(fac, settings, node_id)
    return ids


def _names(g: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["data"]["label"]: n["data"] for n in g["elements"]["nodes"]}


@pytest.mark.parametrize("method", ["ssh", "telnet"])
async def test_lab_graph_from_cli_lldp(
    method: str, fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await _learn(fac, settings, method)
    async with fac() as db:
        g = await graph.build_graph(db, graph.Filters(site=cli_lab.SITE))
    nodes = _names(g)
    assert set(nodes) == {"zt-atn-sim", "zt-xr-sim", "zt-xe-sim", "zt-ext-sim"}
    assert nodes["zt-ext-sim"]["status"] == "external"  # a neighbour zt-nms does not know
    edges = g["elements"]["edges"]
    assert len(edges) == 4  # three P2P links (seen from both ends: one edge each) + the unknown
    known = [e for e in edges if not e["data"]["target"].startswith("x")]
    assert len(known) == 3
    assert all(e["data"]["both_sides"] for e in known)  # A sees B and B sees A
    pairs = {frozenset((e["data"]["source_if"], e["data"]["target_if"])) for e in known}
    assert frozenset(("GigabitEthernet0/0/1", "GigabitEthernet0/0/0/1")) in pairs
    ghost = next(e for e in edges if e["data"]["target"].startswith("x"))
    assert ghost["data"]["state"] == "unknown"
    assert g["meta"]["nodes"] == 4
    assert "lat" in next(iter(nodes.values()))  # the geographic fields are ready (no map yet)


async def test_edge_colours_follow_the_stored_status(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await _learn(fac, settings)
    async with fac() as db:
        for name in ("zt-atn-sim", "zt-xr-sim", "zt-xe-sim"):
            node = await db.get(Node, ids[name])
            assert node is not None
            node.mon_status = "up"
        await db.commit()
        g = await graph.build_graph(db, graph.Filters(site=cli_lab.SITE))
        assert {
            e["data"]["state"] for e in g["elements"]["edges"] if e["data"]["target"][0] == "n"
        } == {"ok"}
        xr = await db.get(Node, ids["zt-xr-sim"])
        assert xr is not None
        xr.mon_status = "down"
        await db.commit()
        g = await graph.build_graph(db, graph.Filters(site=cli_lab.SITE))
        by_pair = {
            frozenset((e["data"]["source"], e["data"]["target"])): e["data"]["state"]
            for e in g["elements"]["edges"]
        }
        down = [s for p, s in by_pair.items() if f"n{ids['zt-xr-sim']}" in p and len(p) == 2]
        assert down
        assert set(down) == {"down"}
        ok = by_pair[frozenset((f"n{ids['zt-atn-sim']}", f"n{ids['zt-xe-sim']}"))]
        assert ok == "ok"
        # stale (the device stopped reporting it) is a warning, never a failure invented
        row = (
            await db.execute(
                select(LldpNeighbor).where(
                    LldpNeighbor.node_id == ids["zt-atn-sim"],
                    LldpNeighbor.remote_node_id == ids["zt-xe-sim"],
                )
            )
        ).scalar_one()
        row.state = "stale"
        other = (
            await db.execute(
                select(LldpNeighbor).where(
                    LldpNeighbor.node_id == ids["zt-xe-sim"],
                    LldpNeighbor.remote_node_id == ids["zt-atn-sim"],
                )
            )
        ).scalar_one()
        other.state = "stale"
        await db.commit()
        g = await graph.build_graph(db, graph.Filters(site=cli_lab.SITE))
        edge = next(
            e
            for e in g["elements"]["edges"]
            if {e["data"]["source"], e["data"]["target"]}
            == {f"n{ids['zt-atn-sim']}", f"n{ids['zt-xe-sim']}"}
        )
        assert edge["data"]["state"] == "warn"
        assert "stale" in edge["classes"]


async def test_filters_by_site_vendor_and_status(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await _learn(fac, settings)
    async with fac() as db:
        other = await db.get(Site, (await db.get(Node, ids["zt-xr-sim"])).site_id)  # type: ignore[union-attr]
        assert other is not None
        from ztnms.core import inventory as inv

        site2 = await inv.save_site(db, site=None, name=f"{cli_lab.SITE}-b")
        for name in ("zt-xr-sim", "zt-xe-sim"):
            n = await db.get(Node, ids[name])
            assert n is not None
            n.site_id = site2.id
        atn = await db.get(Node, ids["zt-atn-sim"])
        assert atn is not None
        atn.mon_status = "up"
        await db.commit()

        only_b = await graph.build_graph(db, graph.Filters(site=f"{cli_lab.SITE}-b"))
        labels = _names(only_b)
        assert {"zt-xr-sim", "zt-xe-sim"} <= set(labels)
        assert "zt-atn-sim" in labels  # a neighbour outside the site shows as context...
        assert only_b["elements"]["nodes"][0]["classes"] is not None
        ctx = [n for n in only_b["elements"]["nodes"] if "context" in n["classes"]]
        assert [n["data"]["label"] for n in ctx] == ["zt-atn-sim"]  # ...dimmed

        up = await graph.build_graph(db, graph.Filters(site=cli_lab.SITE, status="up"))
        assert "zt-atn-sim" in _names(up)
        assert "zt-ext-sim" not in _names(up)  # an unknown neighbour matches no status
        cisco = await graph.build_graph(db, graph.Filters(site=f"{cli_lab.SITE}-b", vendor="Cisco"))
        assert {"zt-xr-sim", "zt-xe-sim"} <= set(_names(cisco))
        assert "zt-atn-sim" in _names(cisco)  # still the context of its links
        nothing = await graph.build_graph(db, graph.Filters(site="no-such-site"))
        assert nothing["elements"]["nodes"] == []


def test_api_page_panels_and_xss_safety(settings: Settings) -> None:
    from tests.integration.webtools import cleanup

    viewer = make_user(settings, UserRole.VIEWER, tag="topo")
    operator = make_user(settings, UserRole.OPERATOR, tag="topop")
    evil = "<img src=x onerror=alert(1)>"

    async def setup() -> tuple[dict[str, int], int]:
        engine = create_engine(settings, pool_size=1)
        try:
            fac = create_session_factory(engine)
            async with fac() as db:
                await cli_lab.clean(db)
            ids = await cli_lab.lab_nodes(fac, settings)
            for node_id in ids.values():
                await lldp.collect_node(fac, settings, node_id)
            async with fac() as db:
                n = await db.get(Node, ids["zt-atn-sim"])
                assert n is not None
                n.sys_name = evil
                row = (
                    (
                        await db.execute(
                            select(LldpNeighbor).where(LldpNeighbor.node_id == ids["zt-atn-sim"])
                        )
                    )
                    .scalars()
                    .first()
                )
                assert row is not None
                await db.commit()
                return ids, row.id
        finally:
            await engine.dispose()

    ids, neighbour_id = run(setup())
    try:
        with client_for(settings, MODULES) as client:
            assert client.get("/api/v1/topology/graph").status_code in (401, 303)
            login(client, viewer)
            page = client.get("/m/topology/")
            assert page.status_code == 200
            assert "cytoscape-3.30.2.min.js" in page.text
            assert re.search(r"/static/js/topology\.js\?v=[0-9a-f]{10}", page.text)
            assert re.search(r"/static/css/app\.css\?v=[0-9a-f]{10}", page.text)  # cache-busting
            assert 'class="topo-canvas"' in page.text
            home = client.get("/").text
            assert home.count(">Ver topología</a>") == 1
            assert "topo-shell" not in home
            assert "cytoscape" not in home
            assert ">Agregar nodo</a>" not in home
            assert ">Importar nodos</a>" not in home
            body = client.get("/api/v1/topology/graph", params={"site": cli_lab.SITE}).json()
            assert {"elements", "meta"} <= set(body)
            evidence = client.get(
                "/api/v1/topology/graph",
                params={"site": cli_lab.SITE, "view": "map", "isolated": 1},
            )
            assert evidence.status_code == 200
            lookup = {
                row["data"]["id"]: row["data"] for row in evidence.json()["elements"]["nodes"]
            }
            node = lookup[f"n{ids['zt-atn-sim']}"]
            assert node["site_id"]
            assert node["alerts"] == {}
            assert node["sample_at"] is None
            assert node["collection_closed"] is False
            assert any(
                n["data"]["node_id"] == ids["zt-xr-sim"]
                for n in body["elements"]["nodes"]
                if "node_id" in n["data"]
            )
            assert (
                client.get("/api/v1/topology/graph", params={"status": "bogus"}).status_code == 200
            )

            node_panel = client.get(f"/m/topology/panel/node/{ids['zt-atn-sim']}")
            assert node_panel.status_code == 200
            assert "<img src=x" not in node_panel.text  # device-controlled text is escaped
            assert "&lt;img" in node_panel.text
            assert "Vecinos LLDP" in node_panel.text
            # a full table: local interface, neighbour, remote interface
            assert "Interfaz local" in node_panel.text
            assert "Interfaz remota" in node_panel.text
            assert 'data-context="Capacidades"' in node_panel.text
            assert "aún no tiene capacidades guardadas" in node_panel.text
            assert 'data-context="Datos"' in node_panel.text
            assert "aún no tiene ítems activados" in node_panel.text
            assert "Actualizar vecinos LLDP (" not in node_panel.text
            link_panel = client.get(f"/m/topology/panel/link/{neighbour_id}")
            assert link_panel.status_code == 200
            assert "GigabitEthernet0/0/" in link_panel.text
            # the validator page renders interfaces that have no optics (regression: it crashed)
            # the live validator is for operators (A9-01)
            assert client.get("/m/validators/result", params={"q": cli_lab.SITE}).status_code == 403
            client.cookies.clear()
            login(client, operator)
            val = client.get("/m/validators/result", params={"q": cli_lab.SITE})
            assert val.status_code == 200
            assert "POP" in val.text
            assert client.get("/m/topology/panel/node/99999999").status_code == 404
            assert client.get("/m/topology/panel/link/99999999").status_code == 404
            listing = client.get("/m/topology/neighbours", params={"site": cli_lab.SITE})
            assert listing.status_code == 200
            assert "&lt;img" in listing.text
            assert "<img src=x" not in listing.text
    finally:

        async def drop() -> None:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    await cli_lab.clean(db)
            finally:
                await engine.dispose()

        run(drop())
        cleanup(settings)
