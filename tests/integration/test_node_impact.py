"""D3: the impact page and API on active LLDP links (synthetic: 198.18.246.0/24, TXN01-02)."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import LldpNeighbor, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery", "cli", "topology"])
CODES = ("TXN01", "TXN02")


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.in_(CODES))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.in_(CODES)))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> dict[str, int]:
    """PE - a - b - c in a chain (c in another POP), plus d linked to the PE and to b (a ring)."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            s1, s2 = Site(name="n1", nemonico="TXN01"), Site(name="n2", nemonico="TXN02")
            db.add_all([s1, s2])
            await db.flush()
            ids: dict[str, int] = {}
            plan = [("pe", "PE", s1), ("a", "acceso", s1), ("b", "acceso", s1),
                    ("c", "acceso", s2), ("d", "acceso", s1), ("lone", "acceso", s2)]  # fmt: skip
            for i, (key, role, site) in enumerate(plan, start=1):
                n = Node(mgmt_ip=f"198.18.246.{i}", role=role, site_id=site.id, mon_status="up")
                db.add(n)
                await db.flush()
                ids[key] = n.id
            links = [("pe", "a"), ("a", "b"), ("b", "c"), ("pe", "d"), ("d", "b")]
            for i, (x, y) in enumerate(links):
                db.add(LldpNeighbor(node_id=ids[x], local_if=f"e{i}", remote_chassis_id=f"c{i}",
                                    remote_port_id=f"p{i}", remote_if=f"p{i}",
                                    remote_node_id=ids[y], state="active"))  # fmt: skip
            await db.commit()
            return ids
    finally:
        await engine.dispose()


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    run(_wipe(settings))
    cleanup(settings)
    with client_for(settings, MODULES) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


def test_impact_of_a_node(web: TestClient, settings: Settings) -> None:
    ids = run(_seed(settings))
    login(web, make_user(settings, UserRole.VIEWER))
    # b is the only way to c; a and d keep the PE through the ring
    body = web.get(f"/api/v1/topology/impact/{ids['b']}").json()
    assert [n["id"] for n in body["isolated"]] == [ids["c"]]
    assert body["anchor_kind"] == "pe"
    assert body["unlinked"] == 1  # «lone» has no link: not judged
    # a is on the ring: nothing is isolated, its neighbours are only degraded
    ring = web.get(f"/api/v1/topology/impact/{ids['a']}").json()
    assert ring["isolated"] == []
    assert ids["b"] in [n["id"] for n in ring["degraded"]]
    page = web.get(f"/m/topology/impact/{ids['b']}").text
    assert "enlaces LLDP activos" in page
    assert "TXN02" in page  # the POP of the isolated node
    assert f'href="/inventory/nodes/{ids["c"]}"' in page
    lone = web.get(f"/m/topology/impact/{ids['lone']}").text
    assert "ningún enlace LLDP activo" in lone
    assert web.get("/m/topology/impact/999999").status_code == 404
    assert "Impacto si cae" in web.get(f"/inventory/nodes/{ids['b']}").text


def test_a_lost_link_does_not_count_as_a_backup(web: TestClient, settings: Settings) -> None:
    ids = run(_seed(settings))
    login(web, make_user(settings, UserRole.VIEWER))

    async def stale() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                for r in (
                    await db.execute(select(LldpNeighbor).where(LldpNeighbor.node_id == ids["d"]))
                ).scalars():
                    r.state = "stale"  # the d - b link
                await db.commit()
        finally:
            await engine.dispose()

    run(stale())
    # d - b was stale: the ring is broken, so losing a now isolates b, c (and d only via the PE)
    body = web.get(f"/api/v1/topology/impact/{ids['a']}").json()
    assert {n["id"] for n in body["isolated"]} == {ids["b"], ids["c"]}


def test_alternate_lldp_path_distinguishes_ring_parallel_port_and_stale(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_seed(settings))
    login(web, make_user(settings, UserRole.VIEWER))

    async def arrange(
        *, parallel: bool = False, stale: bool = False, selected_stale: bool = False
    ) -> tuple[int, int]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                ring = await db.scalar(
                    select(LldpNeighbor).where(
                        LldpNeighbor.node_id == ids["pe"],
                        LldpNeighbor.remote_node_id == ids["a"],
                    )
                )
                bridge = await db.scalar(
                    select(LldpNeighbor).where(
                        LldpNeighbor.node_id == ids["b"],
                        LldpNeighbor.remote_node_id == ids["c"],
                    )
                )
                assert ring is not None
                assert bridge is not None
                if selected_stale:
                    ring.state = "stale"
                if not (parallel or stale or selected_stale):
                    db.add(
                        LldpNeighbor(
                            node_id=ids["a"],
                            local_if="p0",
                            remote_node_id=ids["pe"],
                            remote_if="E 0",
                            remote_chassis_id="reverse",
                            remote_port_id="p0",
                            state="active",
                        )
                    )
                if parallel:
                    db.add(
                        LldpNeighbor(
                            node_id=ids["a"],
                            local_if="p10",
                            remote_node_id=ids["pe"],
                            remote_if="e10",
                            remote_chassis_id="parallel",
                            remote_port_id="p10",
                            state="active",
                        )
                    )
                if stale:
                    adjacencies = await db.scalars(
                        select(LldpNeighbor).where(LldpNeighbor.node_id == ids["d"])
                    )
                    for row in adjacencies:
                        row.state = "stale"
                await db.commit()
                return ring.id, bridge.id
        finally:
            await engine.dispose()

    ring, bridge = run(arrange())
    assert "Buscar otro camino LLDP" in web.get(f"/m/topology/panel/link/{ring}").text
    node_route = f"/m/topology/panel/node/{ids['pe']}"

    def observations() -> list[tuple[str, str, str]]:
        panel = web.get(node_route)
        assert panel.status_code == 200
        lldp = panel.text.split('data-context="LLDP">', 1)[1].split("</section>", 1)[0]
        return re.findall(
            r"<code>([^<]+)</code></td>\s*<td>[^<]*<code>([^<]+)</code></td>\s*<td>(Activa|Perdida)</td>",
            lldp,
        )

    assert sorted(observations()) == [
        ("e0", "p0", "Activa"),
        ("e3", "p3", "Activa"),
        ("p0", "E 0", "Activa"),
    ]
    route = f"/m/topology/panel/link/{ring}/alternative"
    response = web.get(route)
    assert response.status_code == 200
    assert "Camino observado de 3 saltos" in response.text
    assert "visto desde un extremo" in response.text
    assert (
        "Sin otro camino en el grafo LLDP registrado"
        in web.get(f"/m/topology/panel/link/{bridge}/alternative").text
    )
    run(arrange(selected_stale=True))
    assert "Buscar otro camino LLDP" in web.get(f"/m/topology/panel/link/{ring}").text
    assert "Camino observado de 3 saltos" in web.get(route).text
    run(arrange(stale=True))
    assert "Sin otro camino en el grafo LLDP registrado" in web.get(route).text
    run(arrange(parallel=True))
    parallel = web.get(route).text
    assert "Enlace paralelo observado" in parallel
    assert "<code>e10</code>" in parallel
    assert "<code>p10</code>" in parallel
    assert sorted(observations()) == [
        ("e0", "p0", "Perdida"),
        ("e3", "p3", "Activa"),
        ("p0", "E 0", "Activa"),
        ("p10", "e10", "Activa"),
    ]
