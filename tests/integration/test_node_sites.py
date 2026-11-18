# ruff: noqa: E501
"""ADR-063: the site is a datum of the node. Import with the site from the file, from the nomenclature
rules or corrected in the preview; filters and the bulk «cambiar de sitio» in Inventario → Nodos; the
sites a node operation leaves empty go on their own (unless they carry their own configuration or
the external graph lists transport for them); legacy sites are left alone. Synthetic nodes
198.18.243.x, sites TXS11-TXS19 and the test vendor «Zt-Nomen»."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from tests.integration.test_excel_import import _drain_jobs
from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    DataSource,
    DataSourceCache,
    NemonicoRule,
    Node,
    NodeCandidate,
    Site,
    SnmpCredential,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
CODES = ["AA101", "ZL508", "TXS11", "TXS12", "TXS13", "TXS14", "TXS15", "TXS16"]
VENDOR = "Zt-Nomen"


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(DataSourceCache).where(DataSourceCache.key.like("pop:TXS%")))
            await db.execute(delete(DataSource).where(DataSource.name == "zt-ns-src"))
            await db.execute(delete(NemonicoRule).where(NemonicoRule.match_vendor == VENDOR))
            await db.execute(delete(Node).where(func.host(Node.mgmt_ip).like("198.18.243.%")))
            await db.execute(delete(Site).where(Site.nemonico.in_(CODES)))
            await db.execute(delete(SnmpCredential).where(SnmpCredential.name == "zt-ns-cred"))
            await db.execute(delete(NodeCandidate).where(NodeCandidate.source == "xlsx"))
            await db.commit()
    finally:
        await engine.dispose()


async def _rule(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            db.add(NemonicoRule(position=1, name="zt test rule", match_vendor=VENDOR, strategy="last_segment",
                                separator="-", segment_from_end=1))  # fmt: skip
            await db.commit()
    finally:
        await engine.dispose()


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    run(_wipe(settings))
    run(_rule(settings))
    cleanup(settings)
    with client_for(settings, MODULES) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


async def _site_of(settings: Settings, ip: str) -> str | None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (
                await db.execute(
                    select(Site.nemonico)
                    .join(Node, Node.site_id == Site.id)
                    .where(func.host(Node.mgmt_ip) == ip)
                )
            ).scalar_one_or_none()
    finally:
        await engine.dispose()


async def _site_exists(settings: Settings, code: str) -> bool:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (
                await db.execute(
                    select(func.count()).select_from(Site).where(Site.nemonico == code)
                )
            ).scalar_one() > 0
    finally:
        await engine.dispose()


async def _add(settings: Settings, ip: str, code: str, **site_fields: object) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = (
                await db.execute(select(Site).where(Site.nemonico == code))
            ).scalar_one_or_none()
            if site is None:
                site = Site(name=f"zt-ns {code}", nemonico=code, **site_fields)
                db.add(site)
                await db.flush()
            node = Node(mgmt_ip=ip, role="otro", site_id=site.id, sys_name=f"nodo-{ip[-1]}")
            db.add(node)
            await db.commit()
            return int(node.id)
    finally:
        await engine.dispose()


def _ids(settings: Settings, ips: list[str]) -> list[str]:
    async def go() -> list[str]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                return [
                    str(i)
                    for i in (
                        await db.execute(select(Node.id).where(func.host(Node.mgmt_ip).in_(ips)))
                    ).scalars()
                ]
        finally:
            await engine.dispose()

    return run(go())


def test_import_site_from_the_file_from_the_nomenclature_or_corrected_in_the_preview(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    csv = (
        "ip,nombre,sitio,rol,vendor\n"
        "198.18.243.1,CSG-A-AA101,AA101,acceso,Huawei\n"  # the file carries the site
        f"198.18.243.2,CSG-NOMBRE-ZL508,,acceso,{VENDOR}\n"  # the nomenclature gives ZL508
        f"198.18.243.3,CSG-NOMBRE-123,,acceso,{VENDOR}\n"  # the name does not give a site
        "198.18.243.4,CSG-X-QQ,,acceso,Huawei\n"  # no rule applies
    )
    r = web.post("/m/discovery/bulk", data={"csrf_token": token, "role": "otro", "list": csv})
    assert r.status_code == 303, r.text
    url = r.headers["location"].split("?")[0]
    prev = web.get(r.headers["location"]).text
    assert "por nomenclatura" in prev  # ZL508 came from the rules
    assert "del archivo" in prev
    assert prev.count("sin sitio") >= 2  # two rows have none
    assert "<strong>2</strong> fila(s) no tienen sitio" in prev
    rows = {
        m.group(1): m.group(2)
        for m in re.finditer(
            r"/rows/(\d+)/site.*?aria-label=\"Sitio de la línea (\d+)\"", prev, re.S
        )
    }
    # correct one row by hand, and give the other the same site with the bulk form
    row_by_line = {line: rid for rid, line in rows.items()}
    fix = web.post(
        f"{url}/rows/{row_by_line['4']}/site", data={"csrf_token": token, "nemonico": "txs11"}
    )
    assert fix.status_code == 303
    bad = web.post(
        f"{url}/rows/{row_by_line['4']}/site", data={"csrf_token": token, "nemonico": "***"}
    )
    assert "site_error" in bad.headers["location"]
    page = web.get(fix.headers["location"]).text
    assert "corregido" in page
    assert "<strong>1</strong> fila(s) no tienen sitio" in page
    allrows = web.post(f"{url}/sites", data={"csrf_token": token, "nemonico": "TXS12"})
    assert "site_set=1" in allrows.headers["location"]
    final = web.get(allrows.headers["location"]).text
    assert "no tienen sitio" not in final
    assert final.count("se agregará") == 4
    # the preview created nothing
    assert not run(_site_exists(settings, "TXS11"))
    assert (
        web.post(f"{url}/confirm", data={"csrf_token": token, "action": "create"}).status_code
        == 303
    )
    assert run(_drain_jobs(settings)) == ["done"]
    assert run(_site_of(settings, "198.18.243.1")) == "AA101"
    assert run(_site_of(settings, "198.18.243.2")) == "ZL508"  # by nomenclature
    assert (
        run(_site_of(settings, "198.18.243.3")) == "TXS11"
    )  # corrected by hand (line 4); created now
    assert (
        run(_site_of(settings, "198.18.243.4")) == "TXS12"
    )  # given with the «all without site» form


def test_the_site_is_a_node_datum_to_search_filter_and_the_menu_has_no_pop_admin(
    web: TestClient, settings: Settings
) -> None:
    run(_add(settings, "198.18.243.11", "TXS13"))
    run(_add(settings, "198.18.243.12", "TXS14"))
    login(web, make_user(settings, UserRole.ADMIN))
    page = web.get("/inventory/nodes", params={"pop": "TXS13"}).text
    assert "198.18.243.11" in page
    assert "198.18.243.12" not in page  # the site filter
    assert "<th>Sitio</th>" in page
    assert "Importar nodos</a>" in page
    assert "Importar nodos y POPs" not in page
    by_search = web.get(
        "/inventory/nodes", params={"q": "TXS14"}
    ).text  # the search also finds a site
    assert "198.18.243.12" in by_search
    assert "198.18.243.11" not in by_search
    assert (
        'href="/inventory/pops"' not in web.get("/").text
    )  # no independent POP administration in the menu
    assert "Cambiar de sitio los seleccionados…" in page
    imp = web.get("/m/discovery/bulk").text
    assert 'value="pops"' not in imp  # no «solo POPs planificados»
    assert "Solo POPs" not in imp


def test_changing_the_site_of_selected_nodes_removes_the_sites_it_empties(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    a = run(_add(settings, "198.18.243.21", "TXS13"))
    run(_add(settings, "198.18.243.22", "TXS13"))
    run(_add(settings, "198.18.243.23", "TXS14"))
    run(_add(settings, "198.18.243.24", "TXS15"))  # keeps its node: stays
    page = web.get("/inventory/nodes", params={"q": "198.18.243.2"}).text
    picked = _ids(settings, ["198.18.243.21", "198.18.243.22", "198.18.243.23"])
    prev = web.post(
        "/inventory/nodes/move/preview",
        data={"csrf_token": csrf_from(page), "node_ids": picked, "nemonico": "txs16"},
    )
    assert prev.status_code == 200
    assert "<strong>TXS16</strong>" in prev.text
    assert "no existe: se crea" in prev.text
    assert (
        "Sitios que quedarían sin nodos (2)" in prev.text
    )  # TXS13 and TXS14; TXS15 is not touched
    assert "se quitará" in prev.text
    assert run(_site_of(settings, "198.18.243.21")) == "TXS13"  # the preview moved nothing
    done = web.post(
        "/inventory/nodes/move", data={"csrf_token": token, "node_ids": picked, "nemonico": "TXS16"}
    )
    assert done.status_code == 200
    assert "3</strong> nodo(s) pasaron al sitio <strong>TXS16</strong>" in done.text
    assert "Sitios quitados por quedar vacíos (2)" in done.text
    assert [
        run(_site_of(settings, ip)) for ip in ("198.18.243.21", "198.18.243.22", "198.18.243.23")
    ] == ["TXS16"] * 3
    assert not run(_site_exists(settings, "TXS13"))
    assert not run(_site_exists(settings, "TXS14"))
    assert run(_site_exists(settings, "TXS15"))  # untouched
    assert a  # (the node ids were valid)
    bad = web.post(
        "/inventory/nodes/move/preview",
        data={"csrf_token": token, "node_ids": picked, "nemonico": "***"},
    )
    assert "move_error" in bad.headers["location"]


def test_a_site_with_its_own_configuration_or_transport_is_kept_and_legacy_empty_sites_are_left_alone(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))

    async def seed() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                cred = SnmpCredential(name="zt-ns-cred", version="v2c", secret_enc=b"x")
                db.add(cred)
                await db.flush()
                db.add(
                    Site(name="zt-ns TXS11", nemonico="TXS11", snmp_credential_id=cred.id)
                )  # configured
                db.add(Site(name="zt-ns TXS12", nemonico="TXS12"))  # a legacy EMPTY site
                src = DataSource(
                    type="neo4j", name="zt-ns-src", uri="bolt://127.0.0.1:1", active=False
                )
                db.add(src)
                await db.flush()
                db.add(
                    DataSourceCache(
                        source_id=src.id,
                        key="pop:TXS13",
                        payload={"found": True, "hosts": [{"name": "H"}], "links": []},
                    )
                )
                await db.commit()
        finally:
            await engine.dispose()

    run(seed())
    run(_add(settings, "198.18.243.31", "TXS11"))
    run(_add(settings, "198.18.243.32", "TXS13"))
    run(_add(settings, "198.18.243.33", "TXS14"))
    picked = _ids(settings, ["198.18.243.31", "198.18.243.32", "198.18.243.33"])
    done = web.post(
        "/inventory/nodes/move", data={"csrf_token": token, "node_ids": picked, "nemonico": "TXS16"}
    )
    assert done.status_code == 200
    assert (
        "Sitios quitados por quedar vacíos (1)" in done.text
    )  # only TXS14: nothing else hangs from it
    assert "Quedaron para revisión (2)" in done.text
    assert "tiene credenciales, acceso o políticas propias del sitio" in done.text
    assert "el grafo externo lista 1 equipo(s) de transporte" in done.text
    assert run(_site_exists(settings, "TXS11"))  # configuration kept
    assert run(_site_exists(settings, "TXS13"))  # transport kept
    assert not run(_site_exists(settings, "TXS14"))
    assert run(
        _site_exists(settings, "TXS12")
    )  # the legacy empty site: not touched by an unrelated move
    # and the node page still reaches the site's access settings (moved to the node flow)
    node = _ids(settings, ["198.18.243.31"])[0]
    card = web.get(f"/inventory/nodes/{node}").text
    assert "Acceso y credenciales del sitio" in card
    save = web.post(
        f"/inventory/nodes/{node}/site",
        data={
            "csrf_token": token,
            "access": "1",
            "snmp_credential_id": "",
            "cli_method": "ssh",
            "cli_port": "2222",
            "pop_name": "zt-ns TXS16",
        },
    )
    assert save.status_code == 303
    assert "site_saved=1" in save.headers["location"]


def test_deleting_nodes_takes_their_empty_sites_with_them(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    one = run(_add(settings, "198.18.243.41", "TXS13"))
    run(_add(settings, "198.18.243.42", "TXS14"))
    run(_add(settings, "198.18.243.43", "TXS14"))
    # a single deletion: its site was left empty and goes with it
    assert web.post(f"/inventory/nodes/{one}/delete", data={"csrf_token": token}).status_code == 303
    assert not run(_site_exists(settings, "TXS13"))
    # the bulk confirmation offers the emptied site, ticked by default
    page = web.get("/inventory/nodes", params={"q": "198.18.243.4"}).text
    picked = _ids(settings, ["198.18.243.42", "198.18.243.43"])
    prev = web.post(
        "/inventory/nodes/delete/preview", data={"csrf_token": csrf_from(page), "node_ids": picked}
    )
    assert "Sitios que quedarían sin nodos (1)" in prev.text
    assert re.search(r'name="also_pops" value="1" checked', prev.text)
    done = web.post(
        "/inventory/nodes/delete",
        data={
            "csrf_token": token,
            "node_ids": picked,
            "also_pops": "1",
            "pop_ids": re.findall(r'name="pop_ids" value="(\d+)"', prev.text),
        },
    )
    assert done.status_code == 200
    assert "Sitios borrados (1)" in done.text
    assert not run(_site_exists(settings, "TXS14"))
