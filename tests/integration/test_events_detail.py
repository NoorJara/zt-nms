"""«Últimos eventos» (ADR-064): every entry opens its detail (discovery, node added, status change),
«Ver todos los eventos» filters and paginates, old events show only what they kept («detalle no
registrado») and an event whose node was deleted stays readable. Synthetic nodes 198.18.242.x."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Event, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
TAG = "zt-ev"


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(
                delete(Event).where(
                    Event.message.like(f"{TAG}%") | Event.message.like("Nodo 198.18.242.%")
                )
            )
            await db.execute(delete(Node).where(func.host(Node.mgmt_ip).like("198.18.242.%")))
            await db.execute(delete(Site).where(Site.nemonico == "TXE91"))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="zt-ev site", nemonico="TXE91")
            db.add(site)
            await db.flush()
            node = Node(
                mgmt_ip="198.18.242.1",
                role="otro",
                site_id=site.id,
                sys_name="<private>",
                attrs={"import_batch": "batch-xyz"},
            )
            gone = Node(mgmt_ip="198.18.242.2", role="otro", site_id=site.id, sys_name="borrado-1")
            db.add_all([node, gone])
            await db.flush()
            now = datetime.now(UTC)
            ref = {
                "id": node.id,
                "ip": "198.18.242.1",
                "name": None,
                "site": "TXE91",
                "vendor": "Huawei",
                "model": "NE8000",
            }
            ids: dict[str, Event] = {
                "disc": Event(
                    kind="discovery",
                    node_id=node.id,
                    message=f"{TAG} Discovery de 198.18.242.1: 71 componentes",
                    severity="warn",
                    data={
                        "node": ref,
                        "result": "partial",
                        "components": 71,
                        "pdus": 900,
                        "counts": {"base": 12, "interfaces": 54},
                        "tables": {"ifTable": "found", "bgp": "error: timeout"},
                        "errors": {"bgp": "error: timeout"},
                        "stages": [
                            {"stage": "identify", "status": "ok", "reason": ""},
                            {"stage": "lldp", "status": "pending", "reason": ""},
                        ],
                    },
                ),
                "added": Event(
                    kind="node_added",
                    node_id=node.id,
                    message=f"{TAG} Nodo 198.18.242.1 agregado",
                    data={"node": ref, "role": "otro"},
                ),
                "status": Event(
                    kind="status",
                    node_id=node.id,
                    message=f"{TAG} nodo: UP → DOWN (sin respuesta)",
                    severity="error",
                    data={"node": ref, "from": "up", "to": "down", "reason": "sin respuesta SNMP"},
                ),
                "old_disc": Event(
                    kind="discovery", node_id=node.id, message=f"{TAG} Discovery antiguo", data={}
                ),
                "old_status": Event(
                    kind="status", node_id=node.id, message=f"{TAG} estado antiguo", data={}
                ),
                "deleted_ref": Event(
                    kind="status",
                    node_id=None,
                    message=f"{TAG} borrado: UP → DOWN",
                    severity="warn",
                    data={
                        "node": {
                            "id": 99,
                            "ip": "198.18.242.77",
                            "name": "borrado-1",
                            "site": "TXE77",
                        },
                        "from": "up",
                        "to": "down",
                        "reason": "x",
                    },
                ),
                "deleted_old": Event(
                    kind="node_added",
                    node_id=None,
                    message=f"{TAG} Nodo 198.18.242.88 agregado",
                    data={},
                ),
            }
            ids["private"] = Event(
                kind="discovery",
                node_id=node.id,
                message=f"{TAG} Discovery de <private>: 5 componentes",
                data={},
            )
            db.add_all(ids.values())
            for i in range(60):  # pagination: 66 events of this test in total
                db.add(
                    Event(
                        kind="lldp",
                        node_id=node.id,
                        message=f"{TAG} lldp {i:02d}",
                        at=now - timedelta(minutes=i + 1, days=3),
                        data={},
                    )
                )
            await db.commit()
            return {"node": node.id, **{k: int(v.id) for k, v in ids.items()}}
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


def test_discovery_detail_shows_result_capabilities_stages_errors_and_links(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_seed(settings))
    login(web, make_user(settings, UserRole.VIEWER))
    page = web.get(f"/events/{ids['disc']}").text
    assert "parcial (se agotó el presupuesto)" in page
    assert "71" in page
    assert "900 PDUs" in page
    assert "interfaces" in page
    assert "54" in page  # capabilities found, by category
    assert "lldp" in page
    assert "(pendiente)" in page  # the pending stage
    assert "bgp" in page
    assert "error: timeout" in page  # the recorded errors
    assert f"/inventory/nodes/{ids['node']}/catalog" in page
    assert "estado actual" in page  # the catalog link says it is the current state
    assert "/m/discovery/bulk/batch-xyz/review" in page  # the batch, while it exists
    assert "198.18.242.1" in page  # a placeholder sysName shows the IP, not «<private>»
    assert "&lt;private&gt;" not in page


def test_node_added_and_status_change_details(web: TestClient, settings: Settings) -> None:
    ids = run(_seed(settings))
    login(web, make_user(settings, UserRole.VIEWER))
    added = web.get(f"/events/{ids['added']}").text
    assert "Abrir la ficha del nodo" in added
    assert f'/inventory/nodes/{ids["node"]}"' in added
    assert "TXE91" in added
    status = web.get(f"/events/{ids['status']}").text
    assert "Estado anterior" in status
    assert "UP" in status
    assert "Estado nuevo" in status
    assert "DOWN" in status
    assert "sin respuesta SNMP" in status  # the recorded reason
    assert "Hora" in status
    assert f'/inventory/nodes/{ids["node"]}"' in status


def test_old_events_show_only_what_they_kept_and_deleted_nodes_stay_readable(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_seed(settings))
    login(web, make_user(settings, UserRole.VIEWER))
    assert "Detalle no registrado" in web.get(f"/events/{ids['old_disc']}").text
    assert "Detalle no registrado" in web.get(f"/events/{ids['old_status']}").text
    gone = web.get(f"/events/{ids['deleted_ref']}").text
    assert "el nodo fue eliminado" in gone
    assert "198.18.242.77" in gone
    assert "TXE77" in gone  # what the event kept about its node
    assert "Estado anterior" in gone
    old_gone = web.get(f"/events/{ids['deleted_old']}").text
    assert (
        "el nodo fue eliminado" not in old_gone or "detalle no registrado" in old_gone
    )  # no node at all
    assert "Detalle no registrado" in old_gone
    assert web.get("/events/999999999").status_code == 404


def test_the_list_filters_by_node_type_and_date_and_paginates(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_seed(settings))
    login(web, make_user(settings, UserRole.VIEWER))
    page1 = web.get("/events", params={"node": TAG}).text
    assert "página 1 de 2" in page1.lower() or "Página 1 de 2" in page1
    page2 = web.get("/events", params={"node": TAG, "page": 2}).text
    assert "lldp" in page2
    only_status = web.get("/events", params={"node": TAG, "kind": "status"}).text
    assert f"/events/{ids['status']}" in only_status
    assert f"/events/{ids['disc']}" not in only_status
    by_node = web.get("/events", params={"node": "198.18.242.1"}).text
    assert f"/events/{ids['disc']}" in by_node
    assert "(eliminado)" not in by_node
    deleted = web.get(
        "/events", params={"node": "198.18.242.77"}
    ).text  # an event of a deleted node: found by what it kept
    assert "borrado: UP" in deleted
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    recent = web.get("/events", params={"node": TAG, "since": today}).text
    assert f"/events/{ids['disc']}" in recent
    assert "lldp 05" not in recent  # those are three days old
    old = web.get(
        "/events",
        params={"node": TAG, "until": (datetime.now(UTC) - timedelta(days=2)).strftime("%Y-%m-%d")},
    ).text
    assert "lldp 05" in old
    assert f"/events/{ids['disc']}" not in old
    assert (
        "(eliminado)" in web.get("/events", params={"node": TAG, "kind": "status"}).text
    )  # the deleted node's event


def test_the_home_panel_links_every_entry_to_its_detail(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_seed(settings))
    login(web, make_user(settings, UserRole.VIEWER))
    home = web.get("/", params={"ver": "actividad"}).text
    assert "Ver todos los eventos" in home
    assert 'href="/events"' in home
    assert any(
        f'/events/{ids[k]}"' in home for k in ("disc", "added", "status", "old_disc", "deleted_ref")
    )


def test_creating_a_node_records_its_detail_and_anonymous_users_cannot_read_events(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_seed(settings))
    assert web.get(f"/events/{ids['disc']}").status_code in (303, 401)  # not logged in

    async def create() -> dict[str, object]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                site = (await db.execute(select(Site).where(Site.nemonico == "TXE91"))).scalar_one()
                node = await inv.create_node(db, mgmt_ip="198.18.242.50", site_id=site.id)
                await db.commit()
                ev = (
                    await db.execute(
                        select(Event).where(Event.node_id == node.id, Event.kind == "node_added")
                    )
                ).scalar_one()
                return dict(ev.data)
        finally:
            await engine.dispose()

    data = run(create())
    assert data["node"]["ip"] == "198.18.242.50"  # type: ignore[index]
    assert data["node"]["site"] == "TXE91"  # type: ignore[index]


def test_an_old_message_with_the_placeholder_shows_the_node_the_user_can_see(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_seed(settings))
    login(web, make_user(settings, UserRole.VIEWER))
    page = web.get("/events", params={"node": TAG, "kind": "discovery"}).text
    assert "Discovery de 198.18.242.1: 5 componentes" in page
    assert "&lt;private&gt;" not in page
    detail = web.get(f"/events/{ids['private']}").text
    assert "Discovery de 198.18.242.1: 5 componentes" in detail
