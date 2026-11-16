"""D1: the state of a POP in the list and on the map. Synthetic data (198.18.245.0/24, TXM01-04)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import site_status
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Alert, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
CODES = ("TXM01", "TXM02", "TXM03", "TXM04")


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.in_(CODES))
            nodes = select(Node.id).where(Node.site_id.in_(sites))
            await db.execute(delete(Alert).where(Alert.node_id.in_(nodes)))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.in_(CODES)))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            ids: dict[str, int] = {}
            plan = {
                "TXM01": ["down", "down"],  # every node down
                "TXM02": ["up", "down", "unmonitored"],  # some down
                "TXM03": ["up", "up"],  # healthy, but an open alert
                "TXM04": [],  # no nodes
            }
            ip = 1
            for code, statuses in plan.items():
                site = Site(name=code, nemonico=code, tipo="POP", lat=-33.4, lon=-70.6)
                db.add(site)
                await db.flush()
                ids[code] = site.id
                for st in statuses:
                    db.add(Node(mgmt_ip=f"198.18.245.{ip}", role="otro", site_id=site.id,
                                mon_status=st))  # fmt: skip
                    ip += 1
            await db.flush()
            node = (
                await db.execute(select(Node).where(Node.site_id == ids["TXM03"]).limit(1))
            ).scalar_one()
            db.add(Alert(dedup_key="txm03-test", source="rule", node_id=node.id,
                         severity="warning", state="active", title="t"))  # fmt: skip
            await db.commit()
            return ids
    finally:
        await engine.dispose()


async def _states(settings: Settings, ids: list[int] | None) -> dict[int, str]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return {k: v.state for k, v in (await site_status.states(db, ids)).items()}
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


def test_states_of_the_pops(web: TestClient, settings: Settings) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    ids = run(_seed(settings))
    by_id = run(_states(settings, list(ids.values())))
    assert {c: by_id[i] for c, i in ids.items()} == {
        "TXM01": "down",
        "TXM02": "partial",
        "TXM03": "warn",
        "TXM04": "empty",
    }
    # asking for all of them gives the same answer for the POPs with nodes
    everything = run(_states(settings, None))
    assert everything[ids["TXM01"]] == "down"
    assert ids["TXM04"] not in everything  # no nodes: only listed when asked for by id


def test_the_list_and_the_map_show_the_state(web: TestClient, settings: Settings) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    run(_seed(settings))
    page = web.get("/inventory/pops?q=TXM0").text
    assert "<th>Estado</th>" in page
    for label in ("Caído", "Parcial", "Con alertas", "Sin nodos"):
        assert label in page
    marks = {m["nemo"]: m for m in web.get("/inventory/pops/map.json").json()["markers"]}
    assert marks["TXM01"]["status"]["state"] == "down"
    assert marks["TXM02"]["status"]["unmonitored"] == 1
    assert marks["TXM03"]["status"]["alerts"] == 1
    assert marks["TXM04"]["status_color"]
