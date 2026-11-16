# ruff: noqa: E501
"""«Elegir qué monitorear»: sections, «Otras capacidades descubiertas», the confirmation with
intervals and what was already active, and «Ver brechas» with the known reason and the action that
fits. Synthetic batch of 30 nodes (198.19.x, POPs TXB01-05)."""

import re
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select

from tests.integration.test_batch_screens import BATCH, POPS, _wipe
from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import ssh_hostkeys as hk
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, NodeStage, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery", "cli"])
N = 30


def _item(node: int, category: str, metric: str, inst: str = "", every: int = 60) -> dict[str, Any]:
    return {"node_id": node, "category": category, "metric_key": metric, "instance": inst,
            "oid": f"1.3.6.1.4.1.99.{abs(hash((category, metric, inst))) % 9999}", "value_type": "gauge",
            "recommended": True, "suggested_interval_s": every, "attrs": {}}  # fmt: skip


async def _seed(settings: Settings) -> dict[str, int]:
    """node 0 failed, 1 partial, 2 unfinished, 3 complete with SSH not verified, the rest complete."""
    engine = create_engine(settings, pool_size=2)
    ids: dict[str, int] = {}
    try:
        async with create_session_factory(engine)() as db:
            sites = []
            for code in POPS:
                s = Site(name=code, nemonico=code, tipo="POP")
                db.add(s)
                sites.append(s)
            await db.flush()
            nodes = []
            for i in range(N):
                attrs: dict[str, Any] = {"import_batch": BATCH, "import_review": True,
                                         "fingerprint": {"family_label": ("Huawei ATN", "Cisco IOS XE")[i % 2]}}  # fmt: skip
                if i == 1:
                    attrs["discovery"] = {"incomplete": "tiempo"}
                nodes.append(
                    Node(
                        mgmt_ip=f"198.19.0.{i + 1}",
                        role=("PE", "acceso")[i % 2],
                        site_id=sites[i % 5].id,
                        mon_status="up",
                        attrs=attrs,
                        cli_method="ssh" if i == 3 else None,
                    )
                )
            db.add_all(nodes)
            await db.flush()
            ids = {f"n{i}": n.id for i, n in enumerate(nodes)}
            stages: list[dict[str, Any]] = [
                {
                    "node_id": nodes[0].id,
                    "stage": "discover",
                    "status": "failed",
                    "reason": "sin respuesta SNMP",
                },
                {
                    "node_id": nodes[3].id,
                    "stage": "lldp",
                    "status": "skipped",
                    "reason": f"{hk.IDENTITY_PENDING}: la identidad SSH del equipo no está verificada",
                },
            ]
            items: list[dict[str, Any]] = []
            for i, n in enumerate(nodes):
                if i in (0, 2):
                    continue  # failed / unfinished: nothing in the catalog
                stages.append({"node_id": n.id, "stage": "discover", "status": "ok"})
                items += [_item(n.id, "base", "cpu.usage"), _item(n.id, "base", "mem.usage"), _item(n.id, "base", "sensor.fan", "1"), _item(n.id, "environment", "env.fan_state", "1"),
                          _item(n.id, "optics", "optic.rx_power", "1", 300), _item(n.id, "optics", "optic.tx_power", "1", 300), _item(n.id, "optics", "optic.temperature", "1", 300),
                          _item(n.id, "base", "vendor.board_load", "1")]  # fmt: skip
                if i % 2 == 0:  # the equipment's own temperature sensor only on half of them
                    items.append(_item(n.id, "base", "sensor.temperature", "1"))
                if i % 3 == 0:
                    items.append(_item(n.id, "protocols", "bgp.peer_state", "10.0.0.1"))
            await db.execute(insert(NodeStage), stages)
            await db.execute(insert(CatalogItem), items)
            await db.commit()
    finally:
        await engine.dispose()
    return ids


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    run(_wipe(settings))
    cleanup(settings)
    with client_for(settings, MODULES) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


def _plan(page: str) -> tuple[str, str]:
    m = re.search(
        r'name="expect_items" value="(\d+)"><input type="hidden" name="expect_nodes" value="(\d+)"',
        page,
    )
    assert m
    return m.group(1), m.group(2)


def test_sections_columns_and_separated_capabilities(web: TestClient, settings: Settings) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    run(_seed(settings))
    page = web.get(f"/m/discovery/bulk/{BATCH}/review").text
    # the sections, in the order asked for
    heads = list(re.findall(r'<section class="card table-wrap" id="sec-(\w+)">', page))
    assert heads[0] == "salud"
    assert heads.index("salud") < heads.index("opticas") < heads.index("routing")
    assert heads[-1] == "otras"  # «Otras capacidades descubiertas» closes the screen
    for col in ("Encontrada", "No observada", "Pendiente", "Acción"):
        assert f">{col}</th>" in page
    # what the operator asked to keep apart is apart
    for label in (
        "CPU",
        "RAM",
        "Estado de ventiladores",
        "Velocidad de ventiladores",
        "Temperatura",
        "Temperatura del módulo",
        "Potencia de recepción",
        "Potencia de transmisión",
    ):
        assert f"<strong>{label}</strong>" in page, label
    salud = page[page.index('id="sec-salud"') : page.index('id="sec-opticas"')]
    assert "<strong>Estado de ventiladores</strong>" in salud
    assert "<strong>Temperatura del módulo</strong>" not in salud  # that is a transceiver: Ópticas
    assert "<strong>Temperatura del módulo</strong>" in page[page.index('id="sec-opticas"') :]
    # the counts per node: CPU found where it was scanned (28 of 30: not the failed and the unfinished)
    cpu = page[page.index("<strong>CPU</strong>") :][:700]
    assert "28 nodos</a>" in cpu
    assert "Ver brechas" in cpu  # 2 nodes cannot be told: pending
    # the equipment's temperature only on half of the scanned nodes: the others are «no observada»
    temp = page[page.index("<strong>Temperatura</strong>") :][:900]
    assert "14 nodos</a>" in temp
    # what the vocabulary does not name, apart
    assert "Otras capacidades descubiertas" in page
    others = page[page.index('id="sec-otras"') :]
    assert "<code>vendor.board_load</code>" in others
    assert "28 nodos</a>" in others


def test_rows_behind_found_and_the_confirmation_with_intervals_and_already_active(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    run(_seed(settings))
    found = web.get(f"/m/discovery/bulk/{BATCH}/found", params={"category": "base", "cap": "cpu"})
    assert found.status_code == 200
    assert found.text.count("/catalog") == 28  # one row per node that has it, with its counts
    other = web.get(
        f"/m/discovery/bulk/{BATCH}/found",
        params={"category": "base", "metric": "vendor.board_load"},
    )
    assert "vendor.board_load" in other.text
    # several capabilities at once (vocabulary + a discovered metric), with different intervals
    sel = {
        "cap_base__cpu": "1",
        "cap_optics__temp_modulo": "1",
        "metric_base__vendor.board_load": "1",
    }
    pre = web.get(f"/m/discovery/bulk/{BATCH}/review", params=sel).text
    assert "<strong>84</strong> ítems en <strong>28</strong> nodos" in pre  # 3 x 28
    assert "56 ítems cada 60 s" in pre
    assert "28 ítems cada 300 s" in pre  # the optics module temperature
    assert "Temperatura del módulo" in pre
    items, nodes = _plan(pre)
    # the confirmation only works with the numbers that were shown
    stale = web.post(
        f"/m/discovery/bulk/{BATCH}/review/apply",
        data={"csrf_token": token, **sel, "expect_items": "1", "expect_nodes": "1"},
    )
    assert "stale=1" in stale.headers["location"]
    assert run(_active(settings)) == 0
    ok = web.post(
        f"/m/discovery/bulk/{BATCH}/review/apply",
        data={"csrf_token": token, **sel, "expect_items": items, "expect_nodes": nodes},
    )
    assert ok.status_code == 303
    assert run(_active(settings)) == 84
    again = web.get(f"/m/discovery/bulk/{BATCH}/review", params=sel).text
    assert "<strong>0</strong> ítems en <strong>0</strong> nodos" in again
    assert "<strong>84</strong> ya estaban activos" in again  # which ones were already on
    # a filter by POP: only those nodes
    pop = run(_site(settings, "TXB01"))
    sel2 = {"cap_base__ram": "1", "site": str(pop)}
    pre2 = web.get(f"/m/discovery/bulk/{BATCH}/review", params=sel2).text
    i2, n2 = _plan(pre2)
    web.post(
        f"/m/discovery/bulk/{BATCH}/review/apply",
        data={"csrf_token": token, **sel2, "expect_items": i2, "expect_nodes": n2},
    )
    assert run(_active(settings, "mem.usage")) == int(i2)
    assert int(n2) < 28  # not the whole batch: the POP's nodes


async def _active(settings: Settings, metric: str | None = None) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            q = (
                select(func.count())
                .select_from(MonitoredItem)
                .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                .join(Node, Node.id == CatalogItem.node_id)
                .where(Node.attrs["import_batch"].astext == BATCH)
            )
            if metric:
                q = q.where(CatalogItem.metric_key == metric)
            return int((await db.execute(q)).scalar_one())
    finally:
        await engine.dispose()


async def _site(settings: Settings, code: str) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (await db.execute(select(Site.id).where(Site.nemonico == code))).scalar_one()
            )
    finally:
        await engine.dispose()


def test_gaps_say_the_known_reason_and_offer_what_fits(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    ids = run(_seed(settings))
    # CPU: pending on the failed, the partial and the unfinished node
    gap = web.get(
        f"/m/discovery/bulk/{BATCH}/gap",
        params={"category": "base", "cap": "cpu", "kind": "pending"},
    ).text
    assert "El discovery falló: sin respuesta SNMP" in gap
    assert "todavía no terminó" in gap  # the unfinished one
    # the partial node HAS a CPU (found); what it lacks, the equipment's temperature, cannot be affirmed
    part = web.get(
        f"/m/discovery/bulk/{BATCH}/gap",
        params={"category": "base", "cap": "temperatura", "kind": "pending"},
    ).text
    assert "El discovery quedó incompleto (incompleto: tiempo)" in part
    assert "Reintentar el discovery" in gap
    # the equipment's temperature: absent on complete nodes -> the ways to cover it
    absent = web.get(
        f"/m/discovery/bulk/{BATCH}/gap",
        params={"category": "base", "cap": "temperatura", "kind": "absent"},
    ).text
    assert "no la expone en lo que consulta su perfil" in absent
    for action in ("Probar un OID", "Importar una MIB", "Incorporar un comando autorizado"):
        assert action in absent
    assert "/m/mibdb/" in absent
    assert "#monitor-section" in absent
    # Topología depends on the SSH identity: «verificar SSH» instead of a useless OID
    lldp = web.get(
        f"/m/discovery/bulk/{BATCH}/gap",
        params={"category": "lldp", "cap": "lldp", "kind": "absent"},
    ).text
    assert "identidad SSH del equipo no está verificada" in lldp
    assert f"/m/cli/nodes/{ids['n3']}#identidad" in lldp
    # retrying the discovery queues only the nodes that need it, and activates nothing
    r = web.post(f"/m/discovery/bulk/{BATCH}/review/retry", data={"csrf_token": token})
    assert r.status_code == 303
    assert "retried=3" in r.headers["location"]  # failed, partial, unfinished
    assert run(_stages(settings)) == {ids["n0"], ids["n1"], ids["n2"]}
    assert run(_active(settings)) == 0  # the batch stays in review


async def _stages(settings: Settings) -> set[int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(NodeStage.node_id).where(
                    NodeStage.status == "pending", NodeStage.stage.in_(("identify", "discover"))
                )
            )
            return {int(r) for (r,) in rows.all()}
    finally:
        await engine.dispose()
