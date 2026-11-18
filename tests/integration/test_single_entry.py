"""Commit 4: «Nodos» as the single entry. One node form (IP, safe IP, POP, type), the POP created
with the node, the type as a filter, the POP's data edited from the node, and the POP list as a
grouped view of its nodes. Synthetic data only (198.18.234.0/24, POPs TXE*)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AuditLog, Node, Site, SnmpCredential
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    run(_wipe(settings))
    cleanup(settings)
    with client_for(settings, MODULES) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.like("TXE%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.like("TXE%")))
            # the node form creates a v2c profile named after the IP: leave none behind
            await db.execute(
                delete(SnmpCredential).where(SnmpCredential.name.like("v2c-198.18.234.%"))
            )
            await db.commit()
    finally:
        await engine.dispose()


async def _node(settings: Settings, ip: str) -> Node:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (await db.execute(select(Node).where(Node.mgmt_ip == ip))).scalar_one()
    finally:
        await engine.dispose()


async def _site(settings: Settings, nemo: str) -> Site | None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return await pops.by_nemonico(db, nemo)
    finally:
        await engine.dispose()


def _add(web: TestClient, token: str, ip: str, **extra: str):  # type: ignore[no-untyped-def]
    return web.post(
        "/m/discovery/nodes/new",
        data={"csrf_token": token, "mgmt_ip": ip, "community": "synthetic-not-a-secret", **extra},
    )


def test_one_form_creates_the_node_and_its_pop_with_safe_ip_type_and_coordinates(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    r = _add(
        web, token, "198.18.234.1", safe_ip="198.18.235.1", pop="txe01", tipo_nodo="ACSR",
        pop_name="Sitio E1", pop_tipo="RE", pop_lat="-33,45", pop_lon="-70,66",
    )  # fmt: skip
    assert r.status_code == 303, r.text
    node = run(_node(settings, "198.18.234.1"))
    assert (str(node.safe_ip), node.tipo, node.role) == ("198.18.235.1", "ACSR", "acceso")
    pop = run(_site(settings, "TXE01"))  # no checkbox: the POP did not exist, so it was created
    assert pop is not None
    assert (pop.name, pop.tipo, pop.lat, pop.lon) == ("Sitio E1", "RE", -33.45, -70.66)
    # a second node in the same POP does not touch the POP's data
    r = _add(
        web, token, "198.18.234.2", pop="TXE01", pop_name="otro nombre", pop_lat="-1", pop_lon="-1"
    )
    assert r.status_code == 303
    again = run(_site(settings, "TXE01"))
    assert again is not None
    assert (again.name, again.lat) == ("Sitio E1", -33.45)
    # an explicit role wins over the type's default
    _add(web, token, "198.18.234.3", pop="TXE01", tipo_nodo="R6K", role="PE")
    assert run(_node(settings, "198.18.234.3")).role == "PE"
    # wrong values are explained and nothing is created
    bad = _add(web, token, "198.18.234.4", pop="TXE01", tipo_nodo="XYZ")
    assert bad.status_code == 400
    assert "Tipo de nodo desconocido" in bad.text
    bad = _add(web, token, "198.18.234.5", pop="TXE01", safe_ip="no-es-ip")
    assert bad.status_code == 400
    page = web.get("/m/discovery/nodes/new").text
    for field in ('name="safe_ip"', 'name="tipo_nodo"', 'name="pop_lat"', 'name="pop_lon"'):
        assert field in page, field
    assert 'name="create_pop"' not in page  # the checkbox is gone: the POP is created on its own


def test_the_nodes_list_filters_by_type_and_shows_the_safe_ip(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add(web, token, "198.18.234.11", safe_ip="198.18.235.11", pop="TXE02", tipo_nodo="ATN")
    _add(web, token, "198.18.234.12", pop="TXE02", tipo_nodo="PE")
    html = web.get("/inventory/nodes", params={"pop": "TXE02"}).text
    assert "<th>Tipo</th>" in html
    assert "safe 198.18.235.11" in html
    assert 'name="tipo"' in html
    only = web.get("/inventory/nodes", params={"pop": "TXE02", "tipo": "pe"}).text
    assert "198.18.234.12" in only
    assert "198.18.234.11" not in only
    found = web.get(
        "/inventory/nodes", params={"q": "198.18.235.11"}
    ).text  # the safe IP is searchable
    assert "198.18.234.11" in found
    export = web.get("/inventory/export.csv?what=nodes").content.decode("utf-8-sig")
    assert export.splitlines()[0].endswith("Tipo de nodo,IP safe")


def test_the_node_screen_edits_the_data_of_its_pop_and_audits_it(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add(web, token, "198.18.234.21", pop="TXE03", tipo_nodo="ATN")
    node = run(_node(settings, "198.18.234.21"))
    page = web.get(f"/inventory/nodes/{node.id}").text
    assert 'id="site-card"' in page
    assert 'name="lat"' in page
    r = web.post(
        f"/inventory/nodes/{node.id}/site",
        data={"csrf_token": csrf_from(page), "pop_name": "Sitio E3", "tipo": "NOC",
              "lat": "-34,1", "lon": "-71.2"},
    )  # fmt: skip
    assert r.status_code == 303
    pop = run(_site(settings, "TXE03"))
    assert pop is not None
    assert (pop.name, pop.tipo, pop.lat, pop.lon) == ("Sitio E3", "NOC", -34.1, -71.2)
    assert "Datos del sitio guardados" in web.get(r.headers["location"]).text
    # a wrong coordinate is explained and leaves the POP as it was
    bad = web.post(
        f"/inventory/nodes/{node.id}/site",
        data={"csrf_token": csrf_from(page), "lat": "300", "lon": "10"},
    )
    assert "site_error" in bad.headers["location"]
    after = run(_site(settings, "TXE03"))
    assert after is not None
    assert after.lat == -34.1
    # the node's own edit form takes safe IP and type too
    edit = web.get(f"/inventory/nodes/{node.id}/edit").text
    assert 'name="safe_ip"' in edit
    assert 'name="snmp_credential_alt_id"' in edit
    ok = web.post(
        f"/inventory/nodes/{node.id}/edit",
        data={"csrf_token": csrf_from(page), "mgmt_ip": "198.18.234.21", "role": "acceso",
              "safe_ip": "198.18.235.21", "tipo_nodo": "PE"},
    )  # fmt: skip
    assert ok.status_code == 303, ok.text
    edited = run(_node(settings, "198.18.234.21"))
    assert (str(edited.safe_ip), edited.tipo) == ("198.18.235.21", "PE")
    assert (edited.attrs or {}).get("tipo_source") == "manual"  # the operator's choice sticks

    async def audited() -> list[str]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                rows = await db.execute(
                    select(AuditLog.summary).where(AuditLog.action == "site.update")
                )
                return [r for (r,) in rows if "TXE03" in r]
        finally:
            await engine.dispose()

    assert run(audited())  # the change of the POP from the node is in the audit log


def test_the_pop_list_groups_its_nodes_and_the_new_pop_form_is_secondary(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    _add(web, token, "198.18.234.31", pop="TXE04", tipo_nodo="ATN")
    _add(web, token, "198.18.234.32", pop="TXE04", tipo_nodo="R6K")
    pop = run(_site(settings, "TXE04"))
    assert pop is not None
    html = web.get("/inventory/pops", params={"q": "TXE04"}).text
    assert f'hx-get="/inventory/pops/{pop.id}/nodes"' in html  # the row expands to its nodes
    assert "Los POP se crean solos al agregar o importar nodos" in html
    assert "<summary>Nuevo POP" not in html  # no independent creation of sites any more (ADR-063)
    assert "se administran <strong>desde los nodos</strong>" in html
    frag = web.get(f"/inventory/pops/{pop.id}/nodes")
    assert frag.status_code == 200
    for needle in ("198.18.234.31", "198.18.234.32", "ATN", "R6K"):
        assert needle in frag.text, needle
    assert "Sin nodos" in web.get("/inventory/pops/999999999/nodes").text
    # editing a POP still opens its form (not hidden in the secondary block)
    edit = web.get(f"/inventory/pops/{pop.id}").text
    assert "Editar el sitio «TXE04»" in edit
