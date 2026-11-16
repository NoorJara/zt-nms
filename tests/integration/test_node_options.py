"""The options table on the node page: the same closed list for every node, the state of each from
the node's own catalog, and a rule that activates only what was ticked. Synthetic data
(198.18.249.0/24, POP TXL01)."""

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
            sites = select(Site.id).where(Site.nemonico == "TXL01")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico == "TXL01"))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="h", nemonico="TXL01", tipo="POP")
            db.add(site)
            await db.flush()
            node = Node(mgmt_ip="198.18.249.1", role="otro", site_id=site.id)
            db.add(node)
            await db.flush()
            for metric, rec, unit, value in (
                ("cpu.usage", True, "%", 23),
                ("mem.usage", False, "%", 61),
                ("sensor.power", False, "W", 80),
                ("sensor.temperature", False, "C", 40),
            ):
                db.add(CatalogItem(node_id=node.id, category="base", metric_key=metric, instance="",
                                   oid="1.3.6.1.2.1.1.3", value_type="gauge", unit=unit,
                                   recommended=rec, suggested_interval_s=300,
                                   attrs={"value_at_discovery": value}))  # fmt: skip
            await db.commit()
            return int(node.id)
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


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    run(_wipe(settings))
    cleanup(settings)
    with client_for(settings, MODULES) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


def test_the_list_is_fixed_and_each_option_says_what_this_node_has(
    web: TestClient, settings: Settings
) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    node = run(_seed(settings))
    frag = web.get(f"/m/discovery/fragments/node/{node}/monitor").text
    for label in ("CPU", "RAM", "Temperatura", "Voltaje", "Velocidad de ventiladores", "Uptime"):
        assert f"> {label}" in frag
    assert "ahora 23 %" in frag  # found, with the value read at discovery
    assert "no disponible por SNMP estándar en este nodo" in frag  # Voltaje: not in this catalog
    assert 'href="#item-form"' in frag  # …and the usual way to cover the gap
    assert 'href="#cli-item-form"' in frag


def test_a_rule_with_options_activates_only_those_and_the_others_on_request(
    web: TestClient, settings: Settings
) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    node = run(_seed(settings))
    csrf = csrf_from(web.get(f"/inventory/nodes/{node}").text)
    base = {
        "csrf_token": csrf,
        "use_base": "1",
        "picks_base": "1",
        "pick_base_cpu": "1",
        "pick_base_temperatura": "1",
    }
    web.post(f"/m/discovery/nodes/{node}/monitor", data=base)
    assert run(_monitored(settings, node)) == {
        "cpu.usage",
        "sensor.temperature",
    }  # RAM and power not ticked
    again = web.get(f"/m/discovery/fragments/node/{node}/monitor").text
    assert (
        'name="pick_base_temperatura" value="1" checked' in again
    )  # prefilled from the saved rule
    assert 'name="pick_base_ram" value="1" checked' not in again
    web.post(f"/m/discovery/nodes/{node}/monitor", data={**base, "select_base": "all"})
    assert run(_monitored(settings, node)) == {
        "cpu.usage",
        "sensor.temperature",
        "sensor.power",
    }  # «otros»: not RAM
    web.post(f"/m/discovery/nodes/{node}/monitor", data={**base, "pick_base_ram": "1"})
    assert "mem.usage" in run(_monitored(settings, node))
