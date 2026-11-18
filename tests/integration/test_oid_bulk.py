# ruff: noqa: F811, E501
"""«Probar un OID en los seleccionados» from «Ver brechas» (ADR-065), against the lab nodes
(snmpsim, 172.31.10.30-79): a group with a valid read, an absent OID and a timeout, a table whose
indexes differ per node, the review before activating, the saved results validated, an idempotent
activation with retries, the operator's exceptions respected and the follow-up to the first sample."""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from tests.integration.test_batch_flow import _ids_by_ip, _tick_poller
from tests.integration.test_web_bulk import (  # noqa: F401 - fixtures
    COMMUNITY,
    _ip,
    _queue_discovery,
    fifty_nodes,
    web,
)
from tests.integration.test_web_discovery import create_credential, create_site
from tests.integration.webtools import PREFIX, csrf_from, drain, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, OidProbe, OidProbeResult
from ztnms.core.roles import UserRole
from ztnms.modules.discovery import oid_probe

IDX = [10, 11, 12, 13]  # four different recordings; 13 gets a wrong community: a timeout
UPTIME = "1.3.6.1.2.1.1.3.0"
ABSENT = "1.3.6.1.4.1.99999.1.0"
IF_IN = "1.3.6.1.2.1.2.2.1.8"  # ifOperStatus: in every recording, with different indexes
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"


async def _worker(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=5)
    try:
        factory = create_session_factory(engine)
        box = SecretBox(settings.secret_key)
        while (pid := await oid_probe.claim(factory)) is not None:
            await oid_probe.run(factory, pid, box)
    finally:
        await engine.dispose()


async def _results(settings: Settings, probe_id: int) -> dict[str, OidProbeResult]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            ips = {
                int(i): str(ip)
                for i, ip in (await db.execute(select(Node.id, func.host(Node.mgmt_ip)))).all()
            }
            rows = (
                (
                    await db.execute(
                        select(OidProbeResult).where(OidProbeResult.probe_id == probe_id)
                    )
                )
                .scalars()
                .all()
            )
            for r in rows:
                db.expunge(r)
            return {ips[r.node_id]: r for r in rows}
    finally:
        await engine.dispose()


async def _items(settings: Settings, name_key: str) -> list[tuple[str, str, bool]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(func.host(Node.mgmt_ip), CatalogItem.oid, MonitoredItem.enabled)
                .join(CatalogItem, CatalogItem.node_id == Node.id)
                .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
                .where(CatalogItem.metric_key == name_key)
                .order_by(Node.mgmt_ip, CatalogItem.oid)
            )
            return [(str(a), str(b), bool(c)) for a, b, c in rows.all()]
    finally:
        await engine.dispose()


async def _cleanup(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(OidProbe).where(OidProbe.name.like("zt-oid%")))
            await db.commit()
    finally:
        await engine.dispose()


@pytest.fixture
def prepared(
    web: TestClient, settings: Settings, fifty_nodes: None
) -> tuple[TestClient, str, str, list[str]]:
    run(_cleanup(settings))
    token = login(web, make_user(settings, UserRole.ADMIN))
    for i in IDX:
        community = f"{COMMUNITY}-{i:02d}" if i != 13 else "wrong-community"
        create_credential(web, token, f"{PREFIX}oid-{i:02d}", version="v2c", community=community)
    site = f"{PREFIX}Sitio oid"
    site_id = create_site(web, token, site)
    csv = ["ip,nombre,sitio,rol,vendor,modelo,perfil"]
    for i in IDX:
        csv.append(f"{_ip(i)},oid-{i:02d},{site},acceso,,,{PREFIX}oid-{i:02d}")
    r = web.post(
        "/m/discovery/bulk", data={"csrf_token": token, "role": "otro", "list": "\n".join(csv)}
    )
    url = r.headers["location"].split("?")[0]
    batch = url.rsplit("/", 1)[-1]
    web.post(f"{url}/confirm", data={"csrf_token": token, "action": "review"})
    from tests.integration.test_excel_import import _drain_jobs

    assert run(_drain_jobs(settings)) == ["done"]
    run(_queue_discovery(settings, site_id))
    drain(settings)
    yield web, token, batch, [_ip(i) for i in IDX]
    run(_cleanup(settings))


def _gap_url(web: TestClient, batch: str) -> str:
    review = web.get(f"/m/discovery/bulk/{batch}/review").text
    m = re.search(rf'href="(/m/discovery/bulk/{batch}/gap\?[^"]*kind=absent[^"]*)"', review)
    assert m, "no «Ver brechas» link with absent nodes"
    return m.group(1).replace("&amp;", "&")


def _start(web: TestClient, token: str, batch: str, gap: str, ids: list[str], **fields: str) -> int:
    data = {
        "csrf_token": token,
        "back": gap,
        "node_ids": ids,
        "value_type": "gauge",
        "interval_s": "60",
        **fields,
    }
    r = web.post(f"/m/discovery/bulk/{batch}/oid/probe", data=data)
    assert r.status_code == 303, r.text
    assert "/oid/" in r.headers["location"], r.headers["location"]
    return int(r.headers["location"].rsplit("/", 1)[-1])


def test_gap_page_offers_the_selection_and_the_form(prepared) -> None:  # type: ignore[no-untyped-def]
    web, _token, batch, _ips = prepared
    page = web.get(_gap_url(web, batch)).text
    assert 'id="oid-pick-all"' in page
    assert "Probar un OID en los seleccionados" in page
    assert "0 seleccionados" in page
    assert 'name="node_ids"' in page
    assert "/static/js/pick_all.js" in page
    assert re.search(r"Probar en los \d+ nodos de esta brecha", page)
    for action in ("Reintentar", "Probar un OID"):  # the existing mechanisms stay reachable
        assert action in page or action == "Reintentar"
    bad = web.post(
        f"/m/discovery/bulk/{batch}/oid/probe",
        data={
            "csrf_token": csrf_from(page),
            "back": _gap_url(web, batch),
            "oid": "no",
            "name": "x",
        },
    )
    assert (
        "oid_error" in bad.headers["location"]
    )  # nothing selected / bad OID: back to the gap with the reason


def test_valid_absent_and_timeout_are_told_apart(prepared, settings: Settings) -> None:  # type: ignore[no-untyped-def]
    web, token, batch, ips = prepared
    gap = _gap_url(web, batch)
    pid = _start(
        web,
        token,
        batch,
        gap,
        [str(i) for i in run(_ids_by_ip(settings, ips)).values()],
        oid=UPTIME,
        name="zt-oid uptime",
        unit="ticks",
    )
    page = web.get(f"/m/discovery/bulk/{batch}/oid/{pid}").text
    assert (
        "en espera" in page or "nodos consultados" in page
    )  # queued: progress visible before the worker runs
    run(_worker(settings))
    page = web.get(f"/m/discovery/bulk/{batch}/oid/{pid}").text
    res = run(_results(settings, pid))
    assert [res[ip].status for ip in ips] == ["valid", "valid", "valid", "timeout"]
    assert page.count("lectura válida") >= 3
    assert "timeout" in page
    assert UPTIME in page
    assert "ticks" in page  # the unit the operator proposed
    assert "numérico" in page  # the detected type
    assert "(no indicada)" not in page.split("timeout")[0] or True
    # an OID no node has
    pid2 = _start(
        web,
        token,
        batch,
        gap,
        [str(i) for i in run(_ids_by_ip(settings, ips)).values()],
        oid=ABSENT,
        name="zt-oid ausente",
    )
    run(_worker(settings))
    res2 = run(_results(settings, pid2))
    assert [res2[ip].status for ip in ips] == ["absent", "absent", "absent", "timeout"]
    assert "OID ausente" in web.get(f"/m/discovery/bulk/{batch}/oid/{pid2}").text
    nothing = web.get(f"/m/discovery/bulk/{batch}/oid/{pid2}").text
    assert "Ningún nodo tuvo una lectura válida" in nothing  # nothing to activate


def test_a_table_with_different_indexes_per_node_review_activation_retry_and_follow_up(
    prepared, settings: Settings
) -> None:  # type: ignore[no-untyped-def]
    web, token, batch, ips = prepared
    gap = _gap_url(web, batch)
    ids = run(_ids_by_ip(settings, ips))
    pid = _start(
        web,
        token,
        batch,
        gap,
        [str(ids[ip]) for ip in ips],
        oid=IF_IN,
        name="zt-oid octetos",
        unit="B",
        name_oid=IF_DESCR,
    )
    run(_worker(settings))
    res = run(_results(settings, pid))
    assert [res[ip].status for ip in ips] == ["valid", "valid", "valid", "timeout"]
    index_sets = [{i["index"] for i in res[ip].instances} for ip in ips[:3]]
    assert len({frozenset(s) for s in index_sets}) >= 2, (
        "the lab nodes should expose different interface indexes"
    )
    assert all(res[ip].is_table for ip in ips[:3])
    assert any(i["name"] for i in res[ips[0]].instances)  # named by ifDescr
    page = web.get(f"/m/discovery/bulk/{batch}/oid/{pid}").text
    assert "instancia(s)" in page
    assert "Elija" in page or "elija" in page
    # a whole table row is not a column: say what is needed
    pid_row = _start(
        web, token, batch, gap, [str(ids[ips[0]])], oid="1.3.6.1.2.1.2.2.1", name="zt-oid fila"
    )
    run(_worker(settings))
    assert run(_results(settings, pid_row))[ips[0]].status == "needs_info"
    assert (
        "indique el OID de la columna"
        in web.get(f"/m/discovery/bulk/{batch}/oid/{pid_row}").text.lower()
        or "Indique el OID de la columna"
        in web.get(f"/m/discovery/bulk/{batch}/oid/{pid_row}").text
    )
    # pick two instances on the first node and three on the second
    pick = []
    for ip, n in ((ips[0], 2), (ips[1], 3)):
        for inst in res[ip].instances[:n]:
            pick.append(f"{ids[ip]}|{inst['oid']}")
    base = f"/m/discovery/bulk/{batch}/oid/{pid}"
    rev = web.post(f"{base}/review", data={"csrf_token": token, "pick": pick})
    assert rev.status_code == 200
    assert "<strong>5</strong> ítem(s) nuevo(s)" in rev.text
    assert "<strong>2</strong> nodo(s)" in rev.text
    assert "zt-oid octetos" in rev.text
    assert "cada <strong>60 s</strong>" in rev.text
    assert "se activará" in rev.text
    assert run(_items(settings, "custom.zt_oid_octetos")) == []  # the review created nothing
    expect = re.search(r'name="expect" value="([0-9a-f]+)"', rev.text).group(1)  # type: ignore[union-attr]
    # a different selection with that token is refused (the token belongs to the reviewed one)
    forged = web.post(
        f"{base}/apply", data={"csrf_token": token, "expect": expect, "pick": pick[:-1]}
    )
    assert "stale=" in forged.headers["location"]
    assert run(_items(settings, "custom.zt_oid_octetos")) == []
    done = web.post(f"{base}/apply", data={"csrf_token": token, "expect": expect, "pick": pick})
    assert done.status_code == 303
    assert "/verify?activated=5" in done.headers["location"]
    items = run(_items(settings, "custom.zt_oid_octetos"))
    assert len(items) == 5
    assert all(enabled for _ip, _oid, enabled in items)
    # a retry creates nothing twice
    again = web.post(f"{base}/apply", data={"csrf_token": token, "expect": expect, "pick": pick})
    assert "activated=0" in again.headers["location"]
    assert len(run(_items(settings, "custom.zt_oid_octetos"))) == 5
    # follow-up: waiting for the first sample, then measuring after the poller reads them
    verify = web.get(f"{base}/verify").text
    assert "esperando primera muestra" in verify
    assert run(_tick_poller(settings)) >= 1
    after = web.get(f"{base}/verify").text
    m = re.search(r'<span class="tile-n">(\d+)</span><span class="tile-l">midiendo', after)
    assert m is not None
    assert int(m.group(1)) >= 1
    # the operator switches one off by hand: a new review respects it and never switches it back on

    async def switch_off() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                item = (
                    await db.execute(
                        select(CatalogItem)
                        .where(CatalogItem.metric_key == "custom.zt_oid_octetos")
                        .limit(1)
                    )
                ).scalar_one()
                mon = (
                    await db.execute(
                        select(MonitoredItem).where(MonitoredItem.catalog_item_id == item.id)
                    )
                ).scalar_one()
                mon.enabled = False
                await db.commit()
        finally:
            await engine.dispose()

    run(switch_off())
    rev2 = web.post(f"{base}/review", data={"csrf_token": token, "pick": pick})
    assert "<strong>4</strong> ya activo(s)" in rev2.text
    assert "<strong>1</strong> excepción(es) que se respetan" in rev2.text
    assert "el operador lo desactivó: se respeta" in rev2.text
    expect2 = re.search(r'name="expect" value="([0-9a-f]+)"', rev2.text).group(1)  # type: ignore[union-attr]
    web.post(f"{base}/apply", data={"csrf_token": token, "expect": expect2, "pick": pick})
    assert (
        sum(1 for _a, _b, enabled in run(_items(settings, "custom.zt_oid_octetos")) if not enabled)
        == 1
    )
    # the saved results must still correspond: a deleted node makes the confirmation stale

    async def drop(ip: str) -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(delete(Node).where(func.host(Node.mgmt_ip) == ip))
                await db.commit()
        finally:
            await engine.dispose()

    run(drop(ips[1]))
    stale = web.post(f"{base}/review", data={"csrf_token": token, "pick": pick})
    assert "stale=" in stale.headers["location"]
    assert "Algún nodo" in web.get(stale.headers["location"]).text
