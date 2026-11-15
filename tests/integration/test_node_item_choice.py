"""One-by-one choice of the node's items (per-node exceptions to the saved rule).
Synthetic data (198.18.246.0/24, POP TXJ01)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico == "TXJ01")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico == "TXJ01"))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> tuple[int, dict[str, int]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="h", nemonico="TXJ01", tipo="POP")
            db.add(site)
            await db.flush()
            node = Node(mgmt_ip="198.18.246.1", role="otro", site_id=site.id)
            db.add(node)
            await db.flush()
            ids = {}
            for metric, rec in (("cpu.usage", True), ("mem.usage", False)):
                item = CatalogItem(node_id=node.id, category="base", metric_key=metric,
                                   instance="", oid="1.3.6.1.2.1.1.3", value_type="gauge",
                                   recommended=rec, suggested_interval_s=300)  # fmt: skip
                db.add(item)
                await db.flush()
                ids[metric] = int(item.id)
            await db.commit()
            return int(node.id), ids
    finally:
        await engine.dispose()


async def _monitored(settings: Settings, node_id: int) -> set[str]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(CatalogItem.metric_key)
                .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
                .where(CatalogItem.node_id == node_id)
            )
            return set(rows.scalars())
    finally:
        await engine.dispose()


async def _overrides(settings: Settings, node_id: int) -> dict:  # type: ignore[type-arg]
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = await db.get(Node, node_id)
            assert node is not None
            return dict((node.attrs or {}).get("monitor_overrides") or {})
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


def test_items_are_listed_and_chosen_one_by_one(web: TestClient, settings: Settings) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    node, ids = run(_seed(settings))
    csrf = csrf_from(web.get(f"/inventory/nodes/{node}").text)
    save = {"csrf_token": csrf, "use_base": "1"}  # recommended only
    web.post(f"/m/discovery/nodes/{node}/monitor", data=save)
    assert run(_monitored(settings, node)) == {"cpu.usage"}

    listing = web.get(f"/m/discovery/fragments/node/{node}/monitor/items?category=base").text
    assert "cpu.usage" in listing
    assert "mem.usage" in listing  # the not recommended one is listed too, to be ticked

    # untick a recommended one: it stops, and the exception survives a re-save of the rule
    off = web.post(
        f"/m/discovery/nodes/{node}/monitor/item",
        data={"csrf_token": csrf, "item_id": ids["cpu.usage"]},
    )
    assert off.status_code == 200
    assert run(_monitored(settings, node)) == set()
    assert run(_overrides(settings, node))["exclude"] == ["cpu.usage|"]
    web.post(f"/m/discovery/nodes/{node}/monitor", data=save)
    assert run(_monitored(settings, node)) == set()  # the rule does not bring it back

    # tick a not recommended one: it is monitored, also after a re-save
    web.post(
        f"/m/discovery/nodes/{node}/monitor/item",
        data={"csrf_token": csrf, "item_id": ids["mem.usage"], "on": "1"},
    )
    assert run(_monitored(settings, node)) == {"mem.usage"}
    web.post(f"/m/discovery/nodes/{node}/monitor", data=save)
    assert run(_monitored(settings, node)) == {"mem.usage"}
    assert run(_overrides(settings, node))["include"] == ["mem.usage|"]

    # going back to what the rule says clears the exception
    web.post(
        f"/m/discovery/nodes/{node}/monitor/item",
        data={"csrf_token": csrf, "item_id": ids["cpu.usage"], "on": "1"},
    )
    web.post(
        f"/m/discovery/nodes/{node}/monitor/item",
        data={"csrf_token": csrf, "item_id": ids["mem.usage"]},
    )
    assert run(_overrides(settings, node)) == {"include": [], "exclude": []}
    assert run(_monitored(settings, node)) == {"cpu.usage"}


def test_the_item_routes_refuse_what_is_not_this_nodes(web: TestClient, settings: Settings) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    node, _ = run(_seed(settings))
    csrf = csrf_from(web.get(f"/inventory/nodes/{node}").text)
    bad = web.post(
        f"/m/discovery/nodes/{node}/monitor/item", data={"csrf_token": csrf, "item_id": "999999999"}
    )
    assert bad.status_code == 404
    assert (
        web.get(f"/m/discovery/fragments/node/{node}/monitor/items?category=nope").status_code
        == 422
    )
