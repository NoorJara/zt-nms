# ruff: noqa: E501
"""The batch screens (review by capability, results) on synthetic batches: 198.19.0.0/16 nodes, POPs
TXB01-05. No device is involved: the catalog is what a discovery would have saved."""

import re
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, insert, select, text

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    AuditLog,
    CatalogItem,
    MonitoredItem,
    Node,
    NodeStage,
    Site,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
BATCH = "bbbbbbbb-0000-4000-8000-000000000001"
POPS = [f"TXB0{i}" for i in range(1, 6)]


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.in_(POPS))
            ids = select(Node.id).where(Node.site_id.in_(sites))
            await db.execute(
                text(
                    "DELETE FROM sample WHERE item_id IN (SELECT id FROM catalog_item WHERE node_id IN (SELECT id FROM node WHERE site_id IN (SELECT id FROM site WHERE nemonico LIKE 'TXB0%')))"
                )
            )
            await db.execute(delete(Node).where(Node.id.in_(ids)))
            await db.execute(delete(Site).where(Site.nemonico.in_(POPS)))
            await db.commit()
    finally:
        await engine.dispose()


def _state_of(i: int) -> str:
    """complete 70 %, partial 10 %, failed 10 %, unfinished 10 %."""
    return (["complete"] * 7 + ["partial", "failed", "pending"])[i % 10]


async def _seed(settings: Settings, n: int) -> dict[str, Any]:
    """n nodes of the batch with their catalog as a discovery would have left it."""
    engine = create_engine(settings, pool_size=2)
    info: dict[str, Any] = {"complete": 0, "absent_temp": 0, "pending_temp": 0, "ids": []}
    try:
        async with create_session_factory(engine)() as db:
            sites = []
            for code in POPS:
                s = Site(name=code, nemonico=code, tipo="POP")
                db.add(s)
                sites.append(s)
            await db.flush()
            nodes = []
            for i in range(n):
                nodes.append(
                    Node(
                        mgmt_ip=f"198.19.{i // 250}.{i % 250 + 1}",
                        role=("PE", "acceso")[i % 2],
                        site_id=sites[i % 5].id,
                        mon_status="up",
                        attrs={
                            "import_batch": BATCH,
                            "import_review": True,
                            "fingerprint": {
                                "family_label": ("Huawei ATN", "Cisco IOS XE", "Raisecom")[i % 3]
                            },
                            **(
                                {"discovery": {"incomplete": "tiempo"}}
                                if _state_of(i) == "partial"
                                else {}
                            ),
                        },
                    )
                )
            db.add_all(nodes)
            await db.flush()
            stage_rows: list[dict[str, Any]] = []
            items: list[dict[str, Any]] = []
            for i, node in enumerate(nodes):
                st = _state_of(i)
                info["ids"].append(node.id)
                if st in ("complete", "partial"):
                    stage_rows.append({"node_id": node.id, "stage": "discover", "status": "ok"})
                    base = [("cpu.usage", ""), ("mem.usage", "")]
                    if i % 2 == 0:  # half of the nodes expose temperature sensors
                        base.append(("sensor.temperature", "1"))
                    for metric, inst in base:
                        items.append({"node_id": node.id, "category": "base", "metric_key": metric,
                                      "instance": inst, "oid": "1.3.6.1.4.1.99.1", "value_type": "gauge",
                                      "recommended": metric != "sensor.temperature",
                                      "suggested_interval_s": 60, "attrs": {}})  # fmt: skip
                    for ifn in ("1", "2"):
                        items.append({"node_id": node.id, "category": "interfaces", "metric_key": "if.oper_status",
                                      "instance": ifn, "oid": f"1.3.6.1.2.1.2.2.1.8.{ifn}", "value_type": "enum",
                                      "recommended": True, "suggested_interval_s": 60, "attrs": {}})  # fmt: skip
                    if i % 2 == 1:  # no temperature sensors on this node
                        info["absent_temp" if st == "complete" else "pending_temp"] += 1
                else:
                    info["pending_temp"] += 1  # failed or unfinished: cannot be told
                    if st == "failed":
                        stage_rows.append({"node_id": node.id, "stage": "discover",
                                           "status": "failed", "reason": "sin respuesta"})  # fmt: skip
            if stage_rows:
                await db.execute(insert(NodeStage), stage_rows)
            for k in range(0, len(items), 5000):
                await db.execute(insert(CatalogItem), items[k : k + 5000])
            await db.commit()
    finally:
        await engine.dispose()
    return info


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    run(_wipe(settings))
    cleanup(settings)
    with client_for(settings, MODULES) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


def _apply(web: TestClient, token: str, sel: dict[str, str], **flt: str) -> Any:
    """What the screen does: see the numbers of the preview, then confirm exactly those."""
    pre = web.get(f"/m/discovery/bulk/{BATCH}/review", params={**flt, **sel}).text
    m = re.search(
        r'name="expect_items" value="(\d+)"><input type="hidden" name="expect_nodes" value="(\d+)"',
        pre,
    )
    assert m, "the preview did not offer to confirm"
    return web.post(
        f"/m/discovery/bulk/{BATCH}/review/apply",
        data={
            "csrf_token": token,
            **flt,
            **sel,
            "expect_items": m.group(1),
            "expect_nodes": m.group(2),
        },
    )


def _row(page: str, label: str) -> str:
    """The table row of a capability (by its visible label)."""
    start = page.index(f"<strong>{label}</strong>")
    return page[start : page.index("</tr>", start)]


def test_the_review_screen_separates_found_absent_and_pending(
    web: TestClient, settings: Settings
) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    info = run(_seed(settings, 100))
    page = web.get(f"/m/discovery/bulk/{BATCH}/review").text
    assert "Elegir qué monitorear" in page
    assert "completo: 70" in page
    assert "parcial: 10" in page
    assert "falló: 10" in page
    assert "sin terminar: 10" in page
    # temperature: found on half of the nodes that were scanned; «absent» only counts COMPLETE discoveries
    row = _row(page, "Temperatura")
    assert f"{info['absent_temp']} nodos</a>" in row  # absent after a complete discovery
    assert (
        f"{info['pending_temp']} nodos</a>" in row
    )  # cannot be told: partial / failed / unfinished
    assert info["absent_temp"] == 30
    assert info["pending_temp"] == 30
    # CPU is on every node that was scanned (complete + partial = 80); 20 cannot be told yet
    cpu = _row(page, "CPU")
    assert "80 nodos" in cpu
    assert "20 nodos</a>" in cpu  # pending
    assert "—" in cpu  # nothing absent: every complete node has it
    # filters: by discovery result, POP, role and family
    only_failed = web.get(f"/m/discovery/bulk/{BATCH}/review", params={"state": "failed"}).text
    assert "10 de 100 nodos" in only_failed
    assert (
        "10 de 100 nodos"
        in web.get(f"/m/discovery/bulk/{BATCH}/review", params={"state": "pending"}).text
    )
    pop_id = run(_site_id(settings, "TXB01"))
    assert (
        "20 de 100 nodos"
        in web.get(f"/m/discovery/bulk/{BATCH}/review", params={"site": pop_id}).text
    )
    assert (
        "50 de 100 nodos"
        in web.get(f"/m/discovery/bulk/{BATCH}/review", params={"role": "PE"}).text
    )
    assert "Raisecom" in page  # the family is a filter value


async def _site_id(settings: Settings, code: str) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (await db.execute(select(Site.id).where(Site.nemonico == code))).scalar_one()
            )
    finally:
        await engine.dispose()


async def _monitored(settings: Settings) -> tuple[int, int]:
    """(monitored items of the batch, distinct catalog items among them)."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            q = (
                select(
                    func.count(MonitoredItem.id),
                    func.count(func.distinct(MonitoredItem.catalog_item_id)),
                )
                .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                .join(Node, Node.id == CatalogItem.node_id)
                .where(Node.attrs["import_batch"].astext == BATCH)
            )
            a, b = (await db.execute(q)).one()
            return int(a), int(b)
    finally:
        await engine.dispose()


def test_preview_apply_and_repeat_create_nothing_twice(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    run(_seed(settings, 100))
    sel = {"cap_base__cpu": "1", "cap_interfaces__estado": "1"}
    pre = web.get(f"/m/discovery/bulk/{BATCH}/review", params=sel).text
    # 80 scanned nodes x (1 cpu + 2 interfaces)
    assert "<strong>240</strong> ítems en <strong>80</strong> nodos" in pre
    assert run(_monitored(settings)) == (0, 0)  # a preview activates nothing
    # an operator's exception on a node is respected
    run(_exclude(settings, "cpu.usage|"))
    pre = web.get(f"/m/discovery/bulk/{BATCH}/review", params=sel).text
    assert "<strong>239</strong> ítems" in pre
    r = _apply(web, token, sel)
    assert r.status_code == 303
    assert "/results" in r.headers["location"]
    assert run(_monitored(settings)) == (239, 239)
    # the same activation again: nothing is duplicated, nothing else changes
    _apply(web, token, sel)
    assert run(_monitored(settings)) == (239, 239)
    again = web.get(f"/m/discovery/bulk/{BATCH}/review", params=sel).text
    assert "<strong>0</strong> ítems" in again
    assert "<strong>239</strong> ya estaban activos" in again
    # ... and a later selection only adds what is new
    _apply(web, token, {"cap_base__ram": "1"})
    assert run(_monitored(settings)) == (319, 319)
    audit = run(_activate_audits(settings))
    assert audit >= 3  # every activation is audited


async def _exclude(settings: Settings, key: str) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = (
                await db.execute(
                    select(Node)
                    .where(Node.attrs["import_batch"].astext == BATCH)
                    .order_by(Node.id)
                    .limit(1)
                )
            ).scalar_one()
            node.attrs = {**node.attrs, "monitor_overrides": {"exclude": [key]}}
            await db.commit()
    finally:
        await engine.dispose()


async def _activate_audits(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(AuditLog)
                        .where(AuditLog.action == "batch.activate", AuditLog.object_id == BATCH)
                    )
                ).scalar_one()
            )
    finally:
        await engine.dispose()


def test_a_node_with_snmp_ok_and_ssh_pending_can_be_activated(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    run(_seed(settings, 20))
    run(_ssh_pending(settings))
    page = web.get(f"/m/discovery/bulk/{BATCH}/review").text
    assert "CLI pendiente de verificar" in page
    assert "LLDP queda pendiente por identidad" in page
    _apply(web, token, {"cap_base__cpu": "1"})
    assert run(_node_monitored(settings)) > 0  # the SSH-pending node got its SNMP metrics


async def _ssh_pending(settings: Settings) -> None:
    from ztnms.core import ssh_hostkeys as hk

    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = (
                await db.execute(
                    select(Node)
                    .where(
                        Node.attrs["import_batch"].astext == BATCH,
                        Node.id.in_(
                            select(NodeStage.node_id).where(
                                NodeStage.stage == "discover", NodeStage.status == "ok"
                            )
                        ),
                    )
                    .order_by(Node.id)
                    .limit(1)
                )
            ).scalar_one()
            node.cli_method = "ssh"
            db.add(
                NodeStage(
                    node_id=node.id,
                    stage="lldp",
                    status="skipped",
                    reason=f"{hk.IDENTITY_PENDING}: la identidad SSH del equipo no está verificada",
                )
            )
            await db.commit()
            node_id = node.id
        globals()["_PENDING_NODE"] = node_id
    finally:
        await engine.dispose()


async def _node_monitored(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(MonitoredItem)
                        .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                        .where(CatalogItem.node_id == globals()["_PENDING_NODE"])
                    )
                ).scalar_one()
            )
    finally:
        await engine.dispose()


def test_results_counters_and_their_paginated_lists(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    run(_seed(settings, 200))
    _apply(web, token, {"cap_base__cpu": "1", "cap_interfaces__estado": "1"})
    total = run(_monitored(settings))[0]
    assert total == 160 * 3  # 80 % of the 200 nodes were scanned (complete + partial): 3 items each
    page = web.get(f"/m/discovery/bulk/{BATCH}/results").text
    assert (
        f'<span class="tile-n">{total}</span><span class="tile-l">esperando primera muestra' in page
    )  # nothing polled yet
    # the poller starts: some items get a valid sample AFTER activation, some fail
    run(_poll(settings))
    page = web.get(f"/m/discovery/bulk/{BATCH}/results").text
    counts = run(_counts(settings))
    assert f'<span class="tile-n">{counts["measuring"]}</span><span class="tile-l">midiendo' in page
    assert (
        f'<span class="tile-n">{counts["error"]}</span><span class="tile-l">error de lectura'
        in page
    )
    assert counts["measuring"] > 0
    assert counts["error"] > 0
    assert counts["waiting"] > 0
    assert counts["measuring"] + counts["error"] + counts["waiting"] == total
    # each counter opens its list, 50 per page
    lst = web.get(f"/m/discovery/bulk/{BATCH}/results", params={"show": "waiting"}).text
    assert lst.count('<td data-label="Sitio">TXB0') == min(50, counts["waiting"])
    assert 'class="node-ip pending">nombre pendiente' in lst
    assert re.search(r'class="node-name" href="/inventory/nodes/\d+">198\.19\.', lst)
    assert "Página 1 de" in lst
    p2 = web.get(f"/m/discovery/bulk/{BATCH}/results", params={"show": "waiting", "page": 2}).text
    assert "Página 2 de" in p2
    err = web.get(f"/m/discovery/bulk/{BATCH}/results", params={"show": "error"}).text
    assert "timeout de prueba" in err  # the reason of the read error is on the list
    assert (
        "ítem por OID, un comando CLI o un script" in err
    )  # the way to cover a gap stays reachable


async def _poll(settings: Settings) -> None:
    """What the poller records: a valid sample AFTER activation for a third, an error for another
    third, nothing for the rest; plus an item whose only sample is OLDER than its activation."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            ids = [
                i
                for (i,) in (
                    await db.execute(select(MonitoredItem.id).order_by(MonitoredItem.id))
                ).all()
            ]
            third = len(ids) // 3
            await db.execute(
                text(
                    "UPDATE monitored_item SET last_at = now() + interval '1 minute', last_value = 1, last_polled_at = now() WHERE id = ANY(:i)"
                ),
                {"i": ids[:third]},
            )
            await db.execute(
                text(
                    "UPDATE monitored_item SET last_error = 'timeout de prueba', last_polled_at = now() WHERE id = ANY(:i)"
                ),
                {"i": ids[third : 2 * third]},
            )
            # a sample that predates the activation must not count as «midiendo»
            await db.execute(
                text(
                    "UPDATE monitored_item SET last_at = created_at - interval '1 hour', last_value = 1 WHERE id = :i"
                ),
                {"i": ids[-1]},
            )
            await db.commit()
    finally:
        await engine.dispose()


async def _counts(settings: Settings) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = (
                await db.execute(
                    text("""
                SELECT CASE WHEN m.last_error IS NOT NULL THEN 'error'
                            WHEN m.last_at IS NOT NULL AND m.last_at >= m.created_at THEN 'measuring'
                            ELSE 'waiting' END AS st, count(*) AS n
                FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id JOIN node n ON n.id = c.node_id
                WHERE n.attrs->>'import_batch' = :b GROUP BY st"""),
                    {"b": BATCH},
                )
            ).all()
            return {"waiting": 0, "measuring": 0, "error": 0, **{r.st: int(r.n) for r in rows}}
    finally:
        await engine.dispose()


def test_closing_the_review_releases_the_automatic_paths(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    run(_seed(settings, 20))
    assert "esperan su revisión" in web.get(f"/m/discovery/bulk/{BATCH}/review").text
    r = web.post(f"/m/discovery/bulk/{BATCH}/review/close", data={"csrf_token": token})
    assert r.status_code == 303
    page = web.get(f"/m/discovery/bulk/{BATCH}/review").text
    assert "esperan su revisión" not in page
    assert run(_held(settings)) == 0


async def _held(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(Node)
                        .where(
                            Node.attrs["import_batch"].astext == BATCH,
                            Node.attrs.has_key("import_review"),
                        )
                    )
                ).scalar_one()
            )
    finally:
        await engine.dispose()


def test_a_batch_of_1000_nodes_stays_usable(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    t0 = time.monotonic()
    run(_seed(settings, 1000))
    seed_s = time.monotonic() - t0
    timings: dict[str, float] = {}

    def timed(name: str, fn: Any) -> Any:
        t = time.monotonic()
        out = fn()
        timings[name] = time.monotonic() - t
        return out

    prog = timed("progress", lambda: web.get(f"/m/discovery/bulk/{BATCH}/progress"))
    assert prog.status_code in (
        200,
        404,
    )  # no import job for synthetic nodes: only the screens matter
    page = timed(
        "review",
        lambda: web.get(
            f"/m/discovery/bulk/{BATCH}/review",
            params={"cap_base__cpu": "1", "cap_interfaces__estado": "1"},
        ),
    )
    assert "<strong>2400</strong> ítems en <strong>800</strong> nodos" in page.text
    ap = timed(
        "apply",
        lambda: _apply(web, token, {"cap_base__cpu": "1", "cap_interfaces__estado": "1"}),
    )
    assert ap.status_code == 303
    assert run(_monitored(settings)) == (2400, 2400)
    res = timed("results", lambda: web.get(f"/m/discovery/bulk/{BATCH}/results"))
    assert '<span class="tile-n">2400</span>' in res.text
    lst = timed(
        "list",
        lambda: web.get(
            f"/m/discovery/bulk/{BATCH}/results", params={"show": "waiting", "page": 48}
        ),
    )
    assert "Página 48 de 48" in lst.text  # 2400 / 50: the last page is reachable
    assert lst.text.count('<td data-label="Sitio">TXB0') == 50
    gap = timed(
        "gap",
        lambda: web.get(
            f"/m/discovery/bulk/{BATCH}/gap",
            params={"category": "base", "cap": "temperatura", "kind": "pending"},
        ),
    )
    assert gap.status_code == 200
    again = timed(
        "apply again",
        lambda: _apply(web, token, {"cap_base__cpu": "1", "cap_interfaces__estado": "1"}),
    )
    assert again.status_code == 303
    assert run(_monitored(settings)) == (2400, 2400)  # repeating it duplicated nothing
    print(
        f"1000 nodes: seed {seed_s:.1f}s, " + ", ".join(f"{k} {v:.2f}s" for k, v in timings.items())
    )
    assert all(v < 15 for v in timings.values()), timings  # every screen answers in seconds
