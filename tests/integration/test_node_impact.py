"""D3: the impact page and API on active LLDP links (synthetic: 198.18.246.0/24, TXN01-02)."""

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
