"""Point 2: «Qué monitorear» on the node page, with the import's own blocks (category table,
coverage, OID item). Synthetic data (198.18.244.0/24, POP TXH01)."""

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
            sites = select(Site.id).where(Site.nemonico == "TXH01")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico == "TXH01"))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="h", nemonico="TXH01", tipo="POP")
            db.add(site)
            await db.flush()
            node = Node(mgmt_ip="198.18.244.1", role="otro", site_id=site.id)
            db.add(node)
            await db.flush()
            for metric, cat, inst in (
                ("cpu.usage", "base", ""),
                ("if.oper_status", "interfaces", "1"),
            ):
                db.add(CatalogItem(node_id=node.id, category=cat, metric_key=metric, instance=inst,
                                   oid="1.3.6.1.2.1.1.3", value_type="gauge", recommended=True,
                                   suggested_interval_s=300))  # fmt: skip
            await db.commit()
            return int(node.id)
    finally:
        await engine.dispose()


async def _state(settings: Settings, node_id: int) -> tuple[int, int, list]:  # type: ignore[type-arg]
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = await db.get(Node, node_id)
            assert node is not None
            monitored = (
                await db.execute(
                    select(MonitoredItem)
                    .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .where(CatalogItem.node_id == node_id, MonitoredItem.enabled.is_(True))
                )
            ).scalars()
            custom = (
                await db.execute(
                    select(CatalogItem).where(CatalogItem.node_id == node_id,
                                              CatalogItem.origin == "custom")
                )
            ).scalars()  # fmt: skip
            return (
                len(list(monitored)),
                len(list(custom)),
                (node.attrs or {}).get("monitor_rules", []),
            )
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


def test_the_node_page_offers_what_to_monitor_with_the_import_blocks(
    web: TestClient, settings: Settings
) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    node = run(_seed(settings))
    page = web.get(f"/inventory/nodes/{node}").text
    assert f"/m/discovery/fragments/node/{node}/monitor" in page
    frag = web.get(f"/m/discovery/fragments/node/{node}/monitor").text
    assert "Qué monitorear" in frag
    assert 'name="use_base"' in frag  # the category table of the import / the policies
    assert 'name="only_up_interfaces"' in frag
    assert "Este nodo" in frag
    assert "agregar ítem" in frag  # gaps (processes, EIGRP, OSPF...) offer the OID item
    assert 'name="oid"' in frag
    csrf = csrf_from(page)

    saved = web.post(
        f"/m/discovery/nodes/{node}/monitor",
        data={"csrf_token": csrf, "use_base": "1", "select_base": "all"},
    )
    assert saved.status_code == 200
    assert "2 ítems activados" not in saved.text  # only the base category was asked for
    monitored, _custom, rules = run(_state(settings, node))
    assert monitored == 1
    assert rules == [{"category": "base", "match": {"select": "all"}, "interval_s": None}]
    again = web.get(f"/m/discovery/fragments/node/{node}/monitor").text
    assert 'name="use_base" value="1" checked' in again  # prefilled with the node's own rules

    probe = web.post(
        f"/m/discovery/nodes/{node}/items/test",
        data={"csrf_token": csrf, "name": "Procs", "oid": "1.3.6.1.2.1.25.1.6.0"},
    )
    assert probe.status_code == 200  # no SNMP profile on the node: said, not hidden
    assert "perfil SNMP" in probe.text
    bad = web.post(
        f"/m/discovery/nodes/{node}/items", data={"csrf_token": csrf, "name": "x", "oid": "no"}
    )
    assert "El OID debe ser numérico" in bad.text
    form = {
        "csrf_token": csrf,
        "name": "Procesos",
        "oid": "1.3.6.1.2.1.25.1.6.0",
        "value_type": "gauge",
    }
    ok = web.post(f"/m/discovery/nodes/{node}/items", data=form)
    assert "agregado y en monitoreo" in ok.text
    monitored, custom, _ = run(_state(settings, node))
    assert (monitored, custom) == (2, 1)  # the base item + the OID item, both monitored
    dup = web.post(f"/m/discovery/nodes/{node}/items", data=form)
    assert "ya tiene un ítem con ese nombre" in dup.text
    assert (
        web.post("/m/discovery/nodes/999999/monitor", data={"csrf_token": csrf}).status_code == 404
    )
