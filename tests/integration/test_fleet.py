"""«Recomendado por la flota»: peers with the same profile decide, and only with enough of them."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import delete, select

from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core import fleet
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole


@pytest.fixture(autouse=True)
def _clean(settings: Settings) -> Any:
    cleanup(settings)
    yield
    cleanup(settings)


async def _seed(settings: Settings, peers: int, share_with_cpu: int) -> tuple[int, dict[str, int]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name=f"{PREFIX}fleet", nemonico="FLEET")
            db.add(site)
            await db.flush()
            nodes: list[Node] = []
            for i in range(peers + 1):  # the last one is the node asking
                n = Node(
                    mgmt_ip=f"198.18.240.{i + 1}", site_id=site.id, role="otro",
                    profile_id="tw-fleet-profile",
                )  # fmt: skip
                db.add(n)
                nodes.append(n)
            await db.flush()
            items: dict[str, int] = {}
            for i, n in enumerate(nodes):
                for metric in ("cpu.usage", "mem.usage"):
                    c = CatalogItem(
                        node_id=n.id, category="base", metric_key=metric, oid="1.3.6.1",
                        value_type="gauge", suggested_interval_s=60,
                    )  # fmt: skip
                    db.add(c)
                    await db.flush()
                    if n is nodes[-1]:
                        items[metric] = c.id
                        continue
                    on = metric == "mem.usage" or i < share_with_cpu
                    if on:
                        db.add(MonitoredItem(catalog_item_id=c.id, interval_s=60, origin="manual"))
            await db.commit()
            return nodes[-1].id, items
    finally:
        await engine.dispose()


async def _keys(settings: Settings, node_id: int) -> set[str]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = await db.get(Node, node_id)
            assert node is not None
            return await fleet.fleet_keys(db, node)
    finally:
        await engine.dispose()


def test_the_fleet_recommends_what_most_peers_monitor(settings: Settings) -> None:
    node_id, _ = run(_seed(settings, peers=4, share_with_cpu=3))  # cpu: 3/4 = 75 %, mem: 4/4
    assert run(_keys(settings, node_id)) == {"cpu.usage", "mem.usage"}


def test_a_minority_is_not_a_recommendation(settings: Settings) -> None:
    node_id, _ = run(_seed(settings, peers=4, share_with_cpu=2))  # cpu: 2/4 = 50 %
    assert run(_keys(settings, node_id)) == {"mem.usage"}


def test_too_few_peers_is_an_anecdote_not_a_fleet(settings: Settings) -> None:
    node_id, _ = run(_seed(settings, peers=2, share_with_cpu=2))
    assert run(_keys(settings, node_id)) == set()


def test_the_catalog_marks_fleet_items_and_activates_them_on_request(settings: Settings) -> None:
    node_id, items = run(_seed(settings, peers=4, share_with_cpu=4))
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as client:
        csrf = login(client, make_user(settings, UserRole.OPERATOR))
        page = client.get(f"/inventory/nodes/{node_id}/catalog?category=base")
        assert page.status_code == 200
        assert 'title="La mayoría de los nodos con el mismo perfil' in page.text
        assert "Activar recomendados por la flota" in page.text
        saved = client.post(
            f"/inventory/nodes/{node_id}/catalog/base",
            data={
                "csrf_token": csrf,
                "action": "fleet",
                "shown": [str(i) for i in items.values()],
            },
        )
        assert saved.status_code == 303

    async def enabled() -> set[str]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                rows = await db.execute(
                    select(CatalogItem.metric_key)
                    .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
                    .where(CatalogItem.node_id == node_id, MonitoredItem.enabled)
                )
                return {r[0] for r in rows}
        finally:
            await engine.dispose()

    assert run(enabled()) == {"cpu.usage", "mem.usage"}
    _ = delete
