# ruff: noqa: E501, PT018
"""End to end over simulated nodes of several families (Huawei, Cisco, Raisecom, Ericsson, generic
Linux) and the failure cases: import -> discovery (complete, partial, timeout) -> choose capabilities
and interfaces by UP and description -> activate -> samples from the real poller against the
simulator -> an OID the node does not have -> an interface that falls and recovers. Repeating
every operation must not duplicate nodes, catalog items or monitored items.

The simulator is static: the interface fall is injected where the poller turns the device's answer
into a sample (the real SNMP read happens; one ifOperStatus value is replaced), so the poller, the
state change, the evaluator and the alert are the real ones."""

import asyncio
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text

from tests.integration.test_excel_import import _drain_jobs
from tests.integration.test_iface_selection import _apply, _plan
from tests.integration.test_web_bulk import _queue_discovery
from tests.integration.test_web_discovery import create_credential, create_site
from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from tests.integration.webtools import drain as drain_pipeline
from ztnms.core import batch_review, custom_items
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    Alert,
    CatalogItem,
    MonitoredItem,
    Node,
    NodeComponent,
    Site,
    SnmpCredential,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.alerting.evaluator import Evaluator
from ztnms.modules.poller import runner
from ztnms.modules.poller.worker import Poller

# ip, community, family of the recording
FAMILIES = {
    "172.31.10.17": ("zt-huawei", "huawei"),
    "172.31.10.12": ("zt-cisco", "cisco"),
    "172.31.10.14": ("zt-raisecom", "raisecom"),
    "172.31.10.15": ("zt-ericsson", "ericsson"),
    "172.31.10.13": ("zt-generic", "generic"),
}
PARTIAL_IP = "172.31.10.11"  # vrp_ne8000, in a site whose discovery budget is tiny
DEAD_IP = "172.31.10.99"  # nothing answers here: the discovery times out
ALL_IPS = [*FAMILIES, PARTIAL_IP, DEAD_IP]
ABSENT_OID = "1.3.6.1.4.1.99999.9.9.0"
SITE_OK, SITE_PARTIAL, SITE_DEAD = (f"{PREFIX}fam ok", f"{PREFIX}fam parcial", f"{PREFIX}fam caido")
CREDS = {
    c: f"{PREFIX}fam-{c}"
    for c in ("zt-huawei", "zt-cisco", "zt-raisecom", "zt-ericsson", "zt-generic")
}


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            nodes = select(Node.id).where(func.host(Node.mgmt_ip).in_(ALL_IPS))
            items = select(CatalogItem.id).where(CatalogItem.node_id.in_(nodes))
            await db.execute(
                text(
                    "DELETE FROM sample WHERE item_id IN (SELECT id FROM catalog_item WHERE node_id IN (SELECT id FROM node WHERE host(mgmt_ip) = ANY(:ips)))"
                ),
                {"ips": ALL_IPS},
            )
            await db.execute(
                text(
                    "DELETE FROM sample_status WHERE item_id IN (SELECT id FROM catalog_item WHERE node_id IN (SELECT id FROM node WHERE host(mgmt_ip) = ANY(:ips)))"
                ),
                {"ips": ALL_IPS},
            )
            await db.execute(delete(Alert).where(Alert.node_id.in_(nodes)))
            await db.execute(
                delete(Alert)
                .where(Alert.dedup_key.like("item:%"))
                .where(
                    Alert.dedup_key.in_(
                        [f"item:{i}:if.oper_status" for (i,) in (await db.execute(items)).all()]
                    )
                )
            )
            await db.execute(delete(Node).where(func.host(Node.mgmt_ip).in_(ALL_IPS)))
            await db.execute(delete(Site).where(Site.name.in_([SITE_OK, SITE_PARTIAL, SITE_DEAD])))
            await db.execute(
                delete(SnmpCredential).where(SnmpCredential.name.in_(list(CREDS.values())))
            )
            await db.commit()
    finally:
        await engine.dispose()


@pytest.fixture
def web(settings: Settings) -> Iterator[tuple[TestClient, str]]:
    run(_wipe(settings))
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery", "alerting"])) as c:
        yield c, login(c, make_user(settings, UserRole.ADMIN))
    run(_wipe(settings))
    cleanup(settings)


def _csv(creds: dict[str, int]) -> str:
    rows = ["ip_gestion,nodo,sitio,rol,perfil"]
    for n, (ip, (community, _fam)) in enumerate(FAMILIES.items()):
        rows.append(f"{ip},fam-{n},{SITE_OK},acceso,{CREDS[community]}")
    rows.append(f"{PARTIAL_IP},fam-parcial,{SITE_PARTIAL},acceso,{CREDS['zt-huawei']}")
    rows.append(f"{DEAD_IP},fam-caido,{SITE_DEAD},acceso,{CREDS['zt-huawei']}")
    return "\n".join(rows)


async def _counts(settings: Settings) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            nodes = select(Node.id).where(func.host(Node.mgmt_ip).in_(ALL_IPS))
            cat = select(CatalogItem.id).where(CatalogItem.node_id.in_(nodes))

            async def n(stmt) -> int:  # type: ignore[no-untyped-def]
                return int((await db.execute(stmt)).scalar_one())

            return {
                "nodes": await n(
                    select(func.count())
                    .select_from(Node)
                    .where(func.host(Node.mgmt_ip).in_(ALL_IPS))
                ),
                "catalog": await n(
                    select(func.count())
                    .select_from(CatalogItem)
                    .where(CatalogItem.node_id.in_(nodes))
                ),
                "monitored": await n(
                    select(func.count())
                    .select_from(MonitoredItem)
                    .where(MonitoredItem.catalog_item_id.in_(cat))
                ),
                "components": await n(
                    select(func.count())
                    .select_from(NodeComponent)
                    .where(NodeComponent.node_id.in_(nodes))
                ),
            }
    finally:
        await engine.dispose()


async def _discovery_states(settings: Settings, batch: str) -> dict[str, str]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return {n.ip: n.state for n in await batch_review.nodes(db, batch)}
    finally:
        await engine.dispose()


async def _identity(settings: Settings) -> dict[str, tuple[str | None, str | None, str]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(func.host(Node.mgmt_ip), Node.vendor, Node.family, Node.status).where(
                    func.host(Node.mgmt_ip).in_(ALL_IPS)
                )
            )
            return {str(ip): (v, f, s) for ip, v, f, s in rows.all()}
    finally:
        await engine.dispose()


def _import(web: TestClient, token: str, creds: dict[str, int]) -> tuple[str, int, int]:
    r = web.post(
        "/m/discovery/bulk", data={"csrf_token": token, "role": "otro", "list": _csv(creds)}
    )
    assert r.status_code == 303, r.text
    url = r.headers["location"].split("?")[0]
    return url.rsplit("/", 1)[-1], len(web.get(url).text), 0


def test_families_import_discovery_choose_activate_samples_and_failures(
    web, settings: Settings
) -> None:  # type: ignore[no-untyped-def]
    c, token = web
    creds = {
        community: create_credential(c, token, name, version="v2c", community=community)
        for community, name in CREDS.items()
    }
    sites = {s: create_site(c, token, s) for s in (SITE_OK, SITE_PARTIAL, SITE_DEAD)}
    r = c.post(
        f"/inventory/policies/site/{sites[SITE_PARTIAL]}",
        data={"csrf_token": token, "catalog_mode": "auto", "discovery_max_pdus": "12"},
    )
    assert r.status_code == 303, (
        r.text
    )  # a tiny discovery budget: that site's discovery stops early

    # --- import (review mode) and discovery -------------------------------------------------
    batch, _n, _x = _import(web=c, token=token, creds=creds)
    prev = c.get(f"/m/discovery/bulk/{batch}")
    assert prev.status_code == 200
    conf = c.post(
        f"/m/discovery/bulk/{batch}/confirm", data={"csrf_token": token, "action": "review"}
    )
    assert conf.status_code == 303, conf.text
    assert run(_drain_jobs(settings)) == ["done"]
    assert run(_counts(settings))["nodes"] == len(ALL_IPS)
    for sid in sites.values():
        run(_queue_discovery(settings, sid))
    drain_pipeline(settings)

    states = run(_discovery_states(settings, batch))
    for ip in FAMILIES:
        assert states[ip] == "complete", (ip, states)
    assert states[PARTIAL_IP] == "partial", states  # the budget ended the discovery early
    assert states[DEAD_IP] == "failed", states  # nothing answered: timeout
    ident = run(_identity(settings))
    vendors = {ip: (ident[ip][0] or "").lower() for ip in FAMILIES}
    assert all(vendors.values()), vendors  # each family was identified by itself
    assert len(set(vendors.values())) >= 4, vendors  # distinct vendors / families
    assert ident[DEAD_IP][0] is None  # the node that never answered has no identity
    base = run(_counts(settings))
    assert base["catalog"] > 0 and base["monitored"] == 0  # review mode: nothing activated yet

    # --- repeating the import and the discovery does not duplicate anything ------------------
    again = c.post(
        "/m/discovery/bulk", data={"csrf_token": token, "role": "otro", "list": _csv(creds)}
    )
    page = c.get(again.headers["location"].split("?")[0]).text
    assert "ya existe un nodo con esa IP" in page
    batch2 = again.headers["location"].split("?")[0].rsplit("/", 1)[-1]
    c.post(f"/m/discovery/bulk/{batch2}/confirm", data={"csrf_token": token, "action": "review"})
    run(_drain_jobs(settings))
    for sid in sites.values():
        run(_queue_discovery(settings, sid))
    drain_pipeline(settings)
    assert run(_counts(settings)) == base

    # --- choose capabilities and interfaces by UP -> activate (twice) -------------------------
    sel = {"cap_base__cpu": "1", "if_scope": "filter", "if_up": "1"}
    items, nodes_n, ifaces, _a, _p = _plan(c, batch, **sel)
    assert (
        nodes_n >= 4 and ifaces > 0 and items > ifaces
    )  # cpu items plus one state item per UP interface
    assert _apply(c, token, batch, **sel) == items
    active = run(_counts(settings))
    assert active["monitored"] == items
    assert _plan(c, batch, **sel)[0] == 0  # nothing new to activate
    _apply(c, token, batch, **sel)
    assert run(_counts(settings)) == active  # one item per metric and interface

    # --- samples from the real poller against the simulator ----------------------------------
    result = run(_samples_and_failures(settings, active["monitored"]))
    print(
        "RESULT",
        result,
        "ITEMS",
        items,
        "ifaces",
        ifaces,
        "nodes",
        nodes_n,
        "vendors",
        vendors,
        "base",
        base,
        "active",
        active,
    )
    assert result["with_value"] >= 0.8 * active["monitored"], result  # what the nodes have answered
    assert result["absent_error"], result  # an OID the node does not have: an error, not a value
    assert (
        result["fell"] and result["alert_open"] and result["recovered"] and result["alert_resolved"]
    ), result
    assert (
        result["items_after"] == result["items_before"]
    )  # the fall and the recovery created no items
    assert run(_counts(settings))["monitored"] == active["monitored"] + 1  # + the OID item, once
    assert run(_discovery_states(settings, batch))[DEAD_IP] == "failed"


async def _samples_and_failures(settings: Settings, expected_items: int) -> dict[str, object]:
    engine = create_engine(settings, pool_size=4)
    out: dict[str, object] = {}
    try:
        factory = create_session_factory(engine)
        async with factory() as db:
            generic = (
                await db.execute(select(Node).where(func.host(Node.mgmt_ip) == "172.31.10.13"))
            ).scalar_one()
            spec = custom_items.validate("fam-oid-ausente", ABSENT_OID, "gauge", "", 60)
            added = await custom_items.add_to_node(db, generic, spec, user_id=None)
            assert added is not None
            assert (
                await custom_items.add_to_node(db, generic, spec, user_id=None) is None
            )  # twice: once
            await db.commit()
            mine = [
                i
                for (i,) in (
                    await db.execute(
                        select(MonitoredItem.id)
                        .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                        .join(Node, Node.id == CatalogItem.node_id)
                        .where(func.host(Node.mgmt_ip).in_(ALL_IPS))
                    )
                ).all()
            ]
            foreign = [
                n
                for (n,) in (
                    await db.execute(select(Node.id).where(func.host(Node.mgmt_ip).notin_(ALL_IPS)))
                ).all()
            ]
            oper = (
                await db.execute(
                    select(CatalogItem)
                    .join(Node, Node.id == CatalogItem.node_id)
                    .where(
                        func.host(Node.mgmt_ip) == "172.31.10.17",
                        CatalogItem.metric_key == "if.oper_status",
                    )
                    .order_by(CatalogItem.id)
                    .limit(1)
                )
            ).scalar_one()
            oper_oid, oper_id = runner.norm_oid(oper.oid), oper.id
        out["items_before"] = len(mine)
        flaky = {"down": False}

        async def reader(job: runner.NodeJob) -> runner.Reading:
            reading = await runner.snmp_reader(job)
            if flaky["down"] and oper_oid in reading.values:
                reading.values[oper_oid] = 2  # ifOperStatus down
            return reading

        poller = Poller(factory, settings, reader=reader)
        poller.running = dict.fromkeys(foreign, 99)  # only this test's nodes are polled

        async def poll() -> None:
            async with factory() as db:
                await db.execute(
                    text(
                        "UPDATE monitored_item SET poll_slot_at = NULL, last_polled_at = now() - interval '1 hour' WHERE id = ANY(:ids)"
                    ),
                    {"ids": mine},
                )
                await db.commit()
            await poller.tick()
            await poller.drain()

        await poll()
        async with factory() as db:
            rows = (
                (await db.execute(select(MonitoredItem).where(MonitoredItem.id.in_(mine))))
                .scalars()
                .all()
            )
            out["with_value"] = sum(1 for m in rows if m.last_at is not None)
            absent = [m for m in rows if m.catalog_item_id == added.id]
            out["absent_error"] = bool(
                absent and absent[0].last_at is None and absent[0].last_error
            )
            out["absent_text"] = absent[0].last_error if absent else None
        ev = Evaluator(factory)
        await ev.run_once()
        flaky["down"] = True
        await poll()
        async with factory() as db:
            m = (
                await db.execute(
                    select(MonitoredItem).where(MonitoredItem.catalog_item_id == oper_id)
                )
            ).scalar_one()
            out["fell"] = (m.last_text or "").lower() == "down"
            enabled_after_fall = m.enabled
        await ev.run_once()
        async with factory() as db:
            alert = (
                (
                    await db.execute(
                        select(Alert).where(
                            Alert.dedup_key == f"item:{oper_id}:if.oper_status",
                            Alert.state != "resolved",
                        )
                    )
                )
                .scalars()
                .first()
            )
            out["alert_open"] = alert is not None and enabled_after_fall
        flaky["down"] = False
        await asyncio.sleep(0.2)
        await poll()
        async with factory() as db:
            m = (
                await db.execute(
                    select(MonitoredItem).where(MonitoredItem.catalog_item_id == oper_id)
                )
            ).scalar_one()
            out["recovered"] = (m.last_text or "").lower() == "up"
        await ev.run_once()
        async with factory() as db:
            states = [
                s
                for (s,) in (
                    await db.execute(
                        select(Alert.state).where(
                            Alert.dedup_key == f"item:{oper_id}:if.oper_status"
                        )
                    )
                ).all()
            ]
            out["alert_resolved"] = bool(states) and all(s == "resolved" for s in states)
            out["alerts_seen"] = states
        out["items_after"] = len(mine)
        return out
    finally:
        await engine.dispose()
