# ruff: noqa: E501
"""Inventario → POPs: select and delete several POPs at once, and the POPs a bulk node deletion
leaves empty. Synthetic POPs TXP01-TXP09 and TXN01-TXN03, nodes 198.18.247.x."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from tests.integration.test_excel_import import _drain_jobs
from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AuditLog, DataSource, DataSourceCache, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
EMPTY = [f"TXP0{i}" for i in range(1, 6)]  # five empty POPs
WITH_NODES = "TXP06"
WITH_TRANSPORT = "TXP07"
CODES = [*EMPTY, WITH_NODES, WITH_TRANSPORT, "TXN01", "TXN02", "TXN03"]


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(DataSourceCache).where(DataSourceCache.key.like("pop:TX%")))
            await db.execute(delete(DataSource).where(DataSource.name == "zt-pbd-src"))
            sites = select(Site.id).where(Site.nemonico.in_(CODES))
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
            for code in [*EMPTY, WITH_NODES, WITH_TRANSPORT]:
                site = Site(name=f"pbd {code}", nemonico=code)
                db.add(site)
                await db.flush()
                ids[code] = site.id
            for i in (1, 2):
                db.add(Node(mgmt_ip=f"198.18.247.{i}", role="otro", site_id=ids[WITH_NODES]))
            src = DataSource(
                type="neo4j", name="zt-pbd-src", uri="bolt://127.0.0.1:1", active=False
            )
            db.add(src)
            await db.flush()
            db.add(DataSourceCache(source_id=src.id, key=f"pop:{WITH_TRANSPORT}",
                                   payload={"found": True, "hosts": [{"name": "H1"}, {"name": "H2"}], "links": []}))  # fmt: skip
            await db.commit()
            return ids
    finally:
        await engine.dispose()


async def _exists(settings: Settings, code: str) -> bool:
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


async def _audits(settings: Settings, label: str) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(AuditLog)
                        .where(
                            AuditLog.action == "site.delete", AuditLog.summary.like(f"POP {label}%")
                        )
                    )
                ).scalar_one()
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


def _list(web: TestClient, **params: str) -> str:
    r = web.get("/inventory/pops", params={"q": "pbd", **params})
    assert r.status_code == 200
    return r.text


def test_the_list_has_the_selection_controls_and_the_empty_filter(
    web: TestClient, settings: Settings
) -> None:
    run(_seed(settings))
    login(web, make_user(settings, UserRole.ADMIN))
    page = _list(web)
    assert page.count('id="pop-pick-all"') == 1
    assert 'data-pick-all=".pop-pick"' in page
    assert len(re.findall(r'class="pop-pick" name="site_ids"', page)) == 7
    assert "Borrar los sitios seleccionados…" in page
    assert "0 seleccionados" in page
    assert "/static/js/pick_all.js" in page
    assert (
        "Borrar los 6 sitios vacíos de este filtro…" in page
    )  # 5 empty + the one with transport only
    only_empty = _list(web, empty="1")
    assert len(re.findall(r'class="pop-pick" name="site_ids"', only_empty)) == 6
    assert "TXP06" not in only_empty  # the one with nodes is not empty


def test_preview_cancel_confirm_and_the_recheck(web: TestClient, settings: Settings) -> None:
    ids = run(_seed(settings))
    login(web, make_user(settings, UserRole.ADMIN))
    page = _list(web)
    token = csrf_from(page)
    chosen = [ids[c] for c in [*EMPTY[:3], WITH_NODES, WITH_TRANSPORT]]
    prev = web.post(
        "/inventory/pops/delete/preview",
        data={"csrf_token": token, "site_ids": [str(i) for i in chosen]},
    )
    assert prev.status_code == 200
    assert "Se borrarán <strong>3</strong>" in prev.text
    assert "<strong>2</strong>" in prev.text  # two need a review
    assert "198.18.247.1" in prev.text  # the nodes of the POP that has them are shown
    assert "tiene 2 nodo(s)" in prev.text
    assert "el grafo externo lista 2 equipo(s) de transporte" in prev.text
    # showing the confirmation changes nothing; «Cancelar» is just a link back to the list
    assert all(run(_exists(settings, c)) for c in [*EMPTY, WITH_NODES, WITH_TRANSPORT])
    assert 'href="/inventory/pops">Cancelar' in prev.text

    # between the preview and the confirmation a node arrives in one of the empty POPs
    async def add_node() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                db.add(Node(mgmt_ip="198.18.247.9", role="otro", site_id=ids[EMPTY[0]]))
                await db.commit()
        finally:
            await engine.dispose()

    run(add_node())
    audits_none = run(_audits(settings, WITH_NODES))
    audits_before = run(
        _audits(settings, "TXP02")
    )  # the audit log is append-only: count the new ones
    done = web.post(
        "/inventory/pops/delete",
        data={"csrf_token": csrf_from(prev.text), "site_ids": [str(i) for i in chosen]},
    )
    assert done.status_code == 200
    assert "Sitios borrados (2)" in done.text  # TXP02, TXP03
    assert "Requieren revisión (3)" in done.text
    assert "tiene 1 nodo(s)" in done.text  # TXP01: re-checked at confirmation, now has a node
    assert [run(_exists(settings, c)) for c in EMPTY] == [True, False, False, True, True]
    assert run(_exists(settings, WITH_NODES)) is True
    assert run(_exists(settings, WITH_TRANSPORT)) is True
    assert run(_audits(settings, "TXP02")) == audits_before + 1  # one audit entry per POP deleted
    assert run(_audits(settings, WITH_NODES)) == audits_none  # nothing audited for the one kept


def test_all_the_empty_ones_of_a_filter_in_one_operation(
    web: TestClient, settings: Settings
) -> None:
    run(_seed(settings))
    login(web, make_user(settings, UserRole.ADMIN))
    token = csrf_from(_list(web))
    prev = web.post(
        "/inventory/pops/delete/preview",
        data={"csrf_token": token, "scope": "all_empty", "q": "pbd", "tipo": ""},
    )
    assert "Borrar 6 sitio(s)" in prev.text
    done = web.post(
        "/inventory/pops/delete",
        data={
            "csrf_token": csrf_from(prev.text),
            "site_ids": re.findall(r'name="site_ids" value="(\d+)"', prev.text),
        },
    )
    assert "Sitios borrados (5)" in done.text  # the five empty ones; the one with transport waits
    assert "Requieren revisión (1)" in done.text
    assert [run(_exists(settings, c)) for c in EMPTY] == [False] * 5
    assert run(_exists(settings, WITH_TRANSPORT)) is True
    assert run(_exists(settings, WITH_NODES)) is True


def _csv(rows: list[tuple[str, str]]) -> str:
    return "ip,nombre,sitio,rol\n" + "\n".join(
        f"{ip},n-{ip.split('.')[-1]},{pop},acceso" for ip, pop in rows
    )


def test_import_then_bulk_delete_nodes_offers_the_pops_they_leave_empty(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    rows = [
        ("198.18.247.21", "TXN01"),
        ("198.18.247.22", "TXN01"),
        ("198.18.247.23", "TXN02"),
        ("198.18.247.24", "TXN03"),
    ]
    r = web.post(
        "/m/discovery/bulk", data={"csrf_token": token, "role": "otro", "list": _csv(rows)}
    )
    assert r.status_code == 303, r.text
    url = r.headers["location"].split("?")[0]
    page = web.get(r.headers["location"]).text
    c = web.post(
        f"{url}/confirm", data={"csrf_token": csrf_from(page), "action": "create"}
    )  # nodes and POPs, no discovery
    assert c.status_code == 303
    assert run(_drain_jobs(settings)) == ["done"]
    assert all(run(_exists(settings, c)) for c in ("TXN01", "TXN02", "TXN03"))

    # Inventario: select the nodes of TXN01, TXN02 and ONE of TXN03's... TXN03 has only one node here,
    # so add a second one that stays, to see a POP that is NOT left empty
    async def second_in_txn03() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                sid = (
                    await db.execute(select(Site.id).where(Site.nemonico == "TXN03"))
                ).scalar_one()
                db.add(Node(mgmt_ip="198.18.247.25", role="otro", site_id=sid))
                await db.commit()
        finally:
            await engine.dispose()

    run(second_in_txn03())

    async def node_ids(ips: list[str]) -> list[str]:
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

    picked = run(node_ids(["198.18.247.21", "198.18.247.22", "198.18.247.23", "198.18.247.24"]))
    prev = web.post(
        "/inventory/nodes/delete/preview", data={"csrf_token": csrf_from(page), "node_ids": picked}
    )
    assert prev.status_code == 200
    assert (
        "Sitios que quedarían sin nodos (2)" in prev.text
    )  # TXN01 and TXN02; TXN03 keeps its second node
    assert "TXN01" in prev.text
    assert "TXN02" in prev.text
    assert "Eliminar también los sitios que queden vacíos" in prev.text
    assert "TXN03" not in prev.text.split("Sitios que quedarían")[1]

    # WITHOUT the box: only the nodes go, the POPs stay (empty, registered)
    token2 = csrf_from(prev.text)
    only_nodes = web.post(
        "/inventory/nodes/delete", data={"csrf_token": token2, "node_ids": picked}
    )
    assert only_nodes.status_code == 303
    assert [run(_exists(settings, c)) for c in ("TXN01", "TXN02", "TXN03")] == [True, True, True]

    # the empty ones that stayed can now be removed from the POP list (select + bulk delete)
    lst = _list_q(web, "TXN")
    assert (
        len(re.findall(r'class="pop-pick" name="site_ids"', lst)) == 2
    )  # TXN01, TXN02 (TXN03 keeps a node)

    # WITH the box (a second import, same POPs): re-checked at confirmation
    r2 = web.post(
        "/m/discovery/bulk", data={"csrf_token": token, "role": "otro", "list": _csv(rows[:3])}
    )
    url2 = r2.headers["location"].split("?")[0]
    web.post(
        f"{url2}/confirm",
        data={"csrf_token": csrf_from(web.get(r2.headers["location"]).text), "action": "create"},
    )
    run(_drain_jobs(settings))
    picked2 = run(node_ids(["198.18.247.21", "198.18.247.22", "198.18.247.23"]))
    prev2 = web.post(
        "/inventory/nodes/delete/preview", data={"csrf_token": token2, "node_ids": picked2}
    )
    pop_ids2 = re.findall(r'name="pop_ids" value="(\d+)"', prev2.text)
    assert len(pop_ids2) == 2  # TXN01 and TXN02 would be empty again

    async def add_to_txn01() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                sid = (
                    await db.execute(select(Site.id).where(Site.nemonico == "TXN01"))
                ).scalar_one()
                db.add(Node(mgmt_ip="198.18.247.30", role="otro", site_id=sid))
                await db.commit()
        finally:
            await engine.dispose()

    run(add_to_txn01())  # a node arrives in TXN01 between the preview and the confirmation
    done = web.post(
        "/inventory/nodes/delete",
        data={"csrf_token": token2, "node_ids": picked2, "also_pops": "1", "pop_ids": pop_ids2},
    )
    assert done.status_code == 200
    assert "Sitios borrados (1)" in done.text  # TXN02
    assert "Requieren revisión (1)" in done.text  # TXN01 got a node
    assert "tiene 1 nodo(s)" in done.text
    assert run(_exists(settings, "TXN02")) is False
    assert run(_exists(settings, "TXN01")) is True


def _list_q(web: TestClient, q: str) -> str:
    r = web.get("/inventory/pops", params={"q": q, "empty": "1"})
    assert r.status_code == 200
    return r.text


def test_an_operator_cannot_bulk_delete_pops(web: TestClient, settings: Settings) -> None:
    ids = run(_seed(settings))
    token = login(web, make_user(settings, UserRole.OPERATOR, tag="pbdop"))
    page = _list(web)
    assert 'id="pop-pick-all"' not in page  # no checkboxes without the admin role
    r = web.post(
        "/inventory/pops/delete/preview",
        data={"csrf_token": csrf_from(page) or token, "site_ids": [str(ids[EMPTY[0]])]},
    )
    assert r.status_code in (401, 403)
    assert run(_exists(settings, EMPTY[0])) is True
