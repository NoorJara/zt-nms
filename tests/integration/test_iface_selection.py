# ruff: noqa: E501
"""«Elegir qué monitorear» for interfaces after the discovery (ADR-066): all the interfaces or a
filter by state (UP), selectors and description (ifAlias) with several include / exclude texts,
any / all, interfaces without description told apart; the reviewable list; activation with one item
per metric and interface; UP only chooses what is activated now (a later fall keeps being monitored
and registered); re-activation keeps what was activated and the operator's exceptions; the criteria
saved as a reusable policy. Lab nodes 172.31.10.17 (vrp_ne: 35 interfaces, many with aliases) and
.11 (vrp_ne8000: 19 interfaces, no aliases)."""

import re
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from tests.integration.test_excel_import import _drain_jobs
from tests.integration.test_web_bulk import _queue_discovery
from tests.integration.test_web_discovery import create_credential, create_site
from tests.integration.webtools import (
    PREFIX,
    cleanup,
    client_for,
    csrf_from,
    drain,
    login,
    make_user,
    run,
)
from ztnms.core import monpolicy as mp
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    Alert,
    CatalogItem,
    MonitoredItem,
    MonitoringPolicy,
    MonitoringPolicyBinding,
    Node,
    NodeComponent,
    Site,
    SnmpCredential,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.alerting.evaluator import Evaluator

IPS = ["172.31.10.17", "172.31.10.11"]
CAP = {"cap_interfaces__estado": "1"}


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(MonitoringPolicy).where(MonitoringPolicy.name.like("zt-if%")))
            nodes = select(Node.id).where(func.host(Node.mgmt_ip).in_(IPS))
            await db.execute(delete(Alert).where(Alert.node_id.in_(nodes)))  # the fall's alert
            await db.execute(delete(Alert).where(Alert.title.like("Interfaz caída — 172.31.10.1%")))
            await db.execute(delete(Node).where(func.host(Node.mgmt_ip).in_(IPS)))
            await db.execute(delete(Site).where(Site.name == f"{PREFIX}Sitio if"))
            await db.execute(
                delete(SnmpCredential).where(SnmpCredential.name == f"{PREFIX}if-cred")
            )
            await db.commit()
    finally:
        await engine.dispose()


async def _components(settings: Settings) -> list[tuple[str, str, dict[str, object]]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(func.host(Node.mgmt_ip), NodeComponent.name, NodeComponent.attrs)
                .join(Node, Node.id == NodeComponent.node_id)
                .where(func.host(Node.mgmt_ip).in_(IPS), NodeComponent.kind == "interface")
            )
            return [(str(ip), str(name), dict(a or {})) for ip, name, a in rows.all()]
    finally:
        await engine.dispose()


def oracle(attrs: dict[str, object], *, up: bool = False, physical: bool = False, traffic: bool = False,
           include: list[str] | None = None, exclude: list[str] | None = None, mode: str = "any",
           noalias: str = "auto") -> bool:  # fmt: skip
    """An independent reading of the criteria (plain string operations)."""
    if up and not attrs.get("up"):
        return False
    if physical and not attrs.get("physical"):
        return False
    if traffic and not attrs.get("traffic"):
        return False
    alias = str(attrs.get("alias") or "").strip().lower()
    inc = [t.lower() for t in (include or [])]
    exc = [t.lower() for t in (exclude or [])]
    if not alias:
        if noalias == "exclude":
            return False
        return noalias == "include" or not inc
    if any(t in alias for t in exc):
        return False
    if inc:
        hits = [t in alias for t in inc]
        return all(hits) if mode == "all" else any(hits)
    return True


def _import_lab(web: TestClient, token: str, settings: Settings) -> str:
    """The two lab nodes imported in «descubrir y revisar» mode and discovered (nothing activated)."""
    create_credential(web, token, f"{PREFIX}if-cred", version="v2c", community="zt-huawei")
    site = f"{PREFIX}Sitio if"
    site_id = create_site(web, token, site)
    csv = ["ip,nombre,sitio,rol,vendor,modelo,perfil"]
    for n, ip in enumerate(IPS):
        csv.append(f"{ip},if-{n},{site},acceso,,,{PREFIX}if-cred")
    r = web.post(
        "/m/discovery/bulk", data={"csrf_token": token, "role": "otro", "list": "\n".join(csv)}
    )
    url = r.headers["location"].split("?")[0]
    web.post(f"{url}/confirm", data={"csrf_token": token, "action": "review"})
    assert run(_drain_jobs(settings)) == ["done"]
    run(_queue_discovery(settings, site_id))
    drain(settings)
    return url.rsplit("/", 1)[-1]


@pytest.fixture
def lab(settings: Settings) -> Iterator[tuple[TestClient, str, str]]:
    run(_wipe(settings))
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery", "alerting"])) as web:
        token = login(web, make_user(settings, UserRole.ADMIN))
        yield web, token, _import_lab(web, token, settings)
    run(_wipe(settings))
    cleanup(settings)


def _plan(web: TestClient, batch: str, **params: str) -> tuple[int, int, int, int, str]:
    """(items, nodes, interfaces, interfaces already active, page) of the review screen."""
    page = web.get(f"/m/discovery/bulk/{batch}/review", params={**CAP, **params}).text
    m = re.search(
        r"se activarían <strong>(\d+)</strong> ítems en <strong>(\d+)</strong> nodos", page
    )
    assert m, page[page.find("Activar en bloque") :][:500]
    f = re.search(
        r"Interfaces: <strong>(\d+)</strong> nodos · <strong>(\d+)</strong> interfaces coinciden(?: \(<strong>(\d+)</strong> con algún)?",
        page,
    )
    ifaces = int(f.group(2)) if f else 0
    already = int(f.group(3) or 0) if f and f.group(3) else 0
    return int(m.group(1)), int(m.group(2)), ifaces, already, page


def _expected(comps: list[tuple[str, str, dict[str, object]]], **crit: object) -> int:
    return sum(1 for _ip, _n, a in comps if oracle(a, **crit))  # type: ignore[arg-type]


def test_every_combination_selects_what_an_independent_reading_selects(
    lab, settings: Settings
) -> None:  # type: ignore[no-untyped-def]
    web, _token, batch = lab
    comps = run(_components(settings))
    assert len(comps) > 40
    assert any(not a.get("alias") for _i, _n, a in comps)  # interfaces without description exist
    assert any(a.get("alias") for _i, _n, a in comps)
    assert any(a.get("up") for _i, _n, a in comps)
    assert any(not a.get("up") for _i, _n, a in comps)
    cases = [
        ({}, {}),  # all the discovered interfaces
        ({"if_scope": "filter", "if_up": "1"}, {"up": True}),
        ({"if_scope": "filter", "if_up": "1", "if_physical": "1"}, {"up": True, "physical": True}),
        ({"if_scope": "filter", "if_traffic": "1"}, {"traffic": True}),
        (
            {"if_scope": "filter", "if_include": "peering\ntransit"},
            {"include": ["peering", "transit"]},
        ),
        (
            {"if_scope": "filter", "if_include": "peering, transit", "if_exclude": "SIX"},
            {"include": ["peering", "transit"], "exclude": ["six"]},
        ),
        (
            {"if_scope": "filter", "if_include": "peering\n5G", "if_mode": "all"},
            {"include": ["peering", "5g"], "mode": "all"},
        ),
        (
            {
                "if_scope": "filter",
                "if_up": "1",
                "if_include": "Six\nManagement",
                "if_exclude": "VRF\n40GE",
            },
            {"up": True, "include": ["six", "management"], "exclude": ["vrf", "40ge"]},
        ),
        (
            {"if_scope": "filter", "if_up": "1", "if_include": "Six\nXG", "if_mode": "all"},
            {"up": True, "include": ["six", "xg"], "mode": "all"},
        ),
        (
            {"if_scope": "filter", "if_up": "1", "if_include": "Six", "if_noalias": "include"},
            {"up": True, "include": ["six"], "noalias": "include"},
        ),
        (
            {"if_scope": "filter", "if_include": "peering", "if_noalias": "include"},
            {"include": ["peering"], "noalias": "include"},
        ),
        (
            {"if_scope": "filter", "if_exclude": "peering", "if_noalias": "exclude"},
            {"exclude": ["peering"], "noalias": "exclude"},
        ),
        (
            {"if_scope": "all", "if_up": "1", "if_include": "peering"},
            {},
        ),  # the criteria only count with «Filtrar»
    ]
    sizes = set()
    for params, crit in cases:
        items, _nodes, ifaces, _already, _page = _plan(web, batch, **params)
        want = _expected(comps, **crit)
        assert ifaces == want, (params, ifaces, want)
        assert items == want, (params, items, want)  # one «Estado» item per interface
        sizes.add(want)
    assert len(sizes) >= 5, sizes  # the combinations really differ: the check is not vacuous


def test_the_reviewable_list_names_the_interface_its_description_and_state(
    lab, settings: Settings
) -> None:  # type: ignore[no-untyped-def]
    web, _token, batch = lab
    page = _plan(web, batch, if_scope="filter", if_up="1")[4]
    listing = page.split("Interfaces que coinciden")[1].split("</details>")[0]
    assert "Descripción (ifAlias)" in page
    assert "sin descripción" in listing  # an UP interface without description is marked as such
    assert 'lv lv-ok">UP<' in listing
    assert 'lv lv-down">DOWN<' not in listing  # UP filter: none DOWN listed
    assert 'lv lv-down">DOWN<' in _plan(web, batch)[4].split("Interfaces que coinciden")[1]
    assert "peering: SIX" in _plan(web, batch, if_scope="filter", if_include="peering")[4]
    assert (
        "peering: SIX"
        not in _plan(web, batch, if_scope="filter", if_include="peering", if_exclude="SIX")[4]
    )
    assert re.search(
        r"Interfaces: <strong>\d+</strong> nodos · <strong>\d+</strong> interfaces coinciden", page
    )


async def _state(settings: Settings, metric: str) -> list[tuple[str, str, bool]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(func.host(Node.mgmt_ip), CatalogItem.instance, MonitoredItem.enabled)
                .join(CatalogItem, CatalogItem.node_id == Node.id)
                .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
                .where(func.host(Node.mgmt_ip).in_(IPS), CatalogItem.metric_key == metric)
                .order_by(Node.mgmt_ip, CatalogItem.instance)
            )
            return [(str(a), str(b), bool(c)) for a, b, c in rows.all()]
    finally:
        await engine.dispose()


def _apply(web: TestClient, token: str, batch: str, **params: str) -> int:
    items, nodes, _i, _a, _p = _plan(web, batch, **params)
    r = web.post(
        f"/m/discovery/bulk/{batch}/review/apply",
        data={
            "csrf_token": token,
            **CAP,
            **params,
            "expect_items": str(items),
            "expect_nodes": str(nodes),
        },
    )
    assert r.status_code == 303, r.text
    return items


async def _fall_one(settings: Settings) -> dict[str, bool]:
    """One activated interface goes DOWN: its catalog flag changes and its next sample says «down»."""
    engine = create_engine(settings, pool_size=1)
    try:
        factory = create_session_factory(engine)
        async with factory() as db:
            row = (
                await db.execute(
                    select(MonitoredItem, CatalogItem, NodeComponent)
                    .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .join(NodeComponent, NodeComponent.id == CatalogItem.component_id)
                    .where(CatalogItem.metric_key == "if.oper_status")
                    .limit(1)
                )
            ).first()
            assert row is not None
            mon, item, comp = row
            comp.attrs = {**(comp.attrs or {}), "oper": 2, "up": False}
            mon.last_text, mon.last_value = "down", 2.0
            mon.last_at = mon.last_polled_at = datetime.now(UTC)
            mon.last_error = None
            await db.commit()
            item_id, mon_id = item.id, mon.id
        await Evaluator(factory).run_once()
        async with factory() as db:
            still = await db.get(MonitoredItem, mon_id)
            alert = (
                (
                    await db.execute(
                        select(Alert).where(Alert.dedup_key == f"item:{item_id}:if.oper_status")
                    )
                )
                .scalars()
                .first()
            )
            return {
                "still_enabled": bool(still and still.enabled),
                "alert_opened": alert is not None,
            }
    finally:
        await engine.dispose()


def test_activation_one_item_per_interface_repeat_and_a_fall_after_activating(
    lab, settings: Settings
) -> None:  # type: ignore[no-untyped-def]
    web, token, batch = lab
    comps = run(_components(settings))
    crit = {
        "if_scope": "filter",
        "if_up": "1",
        "if_include": "Six\nManagement",
        "if_exclude": "VRF\n40GE",
    }
    want = _expected(comps, up=True, include=["six", "management"], exclude=["vrf", "40ge"])
    assert want >= 3  # UP and needed (XG0, XG1, Management_loopback); 40GE and VRF are UP but out
    assert _apply(web, token, batch, **crit) == want
    items = run(_state(settings, "if.oper_status"))
    assert len(items) == want
    assert len({(ip, inst) for ip, inst, _e in items}) == want  # one item per metric and interface
    assert all(enabled for _ip, _i, enabled in items)
    again = _plan(web, batch, **crit)  # repeating: nothing is created twice
    assert again[0] == 0
    assert again[3] >= 1, again[4].split("Activar en bloque")[1][
        :900
    ]  # the interfaces already active are told
    _apply(web, token, batch, **crit)
    assert len(run(_state(settings, "if.oper_status"))) == want
    fell = run(_fall_one(settings))  # an activated interface falls later
    assert fell["still_enabled"] is True  # it stays monitored...
    assert fell["alert_opened"] is True  # ...and the fall is registered
    assert _plan(web, batch, **crit)[0] == 0  # the re-plan neither removes nor duplicates it
    assert len(run(_state(settings, "if.oper_status"))) == want


def test_the_operators_exceptions_and_what_was_activated_survive_a_new_activation(
    lab, settings: Settings
) -> None:  # type: ignore[no-untyped-def]
    web, token, batch = lab
    crit = {"if_scope": "filter", "if_up": "1"}
    n = _apply(web, token, batch, **crit)
    assert n >= 2

    async def switch_off() -> tuple[str, str]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                row = (
                    await db.execute(
                        select(MonitoredItem, CatalogItem)
                        .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                        .where(CatalogItem.metric_key == "if.oper_status")
                        .limit(1)
                    )
                ).first()
                assert row is not None
                row[0].enabled = False  # the operator turned this interface off by hand
                await db.commit()
                node = await db.get(Node, row[1].node_id)
                assert node is not None
                return str(node.mgmt_ip), str(row[1].instance)
        finally:
            await engine.dispose()

    off = run(switch_off())
    assert _plan(web, batch, **crit)[0] == 0  # nothing to turn on again
    _apply(web, token, batch, **crit)
    state = run(_state(settings, "if.oper_status"))
    assert [e for ip, inst, e in state if (ip, inst) == off] == [False]  # still off
    assert len(state) == n


def test_the_criteria_are_saved_as_a_reusable_policy(lab, settings: Settings) -> None:  # type: ignore[no-untyped-def]
    web, _token, batch = lab
    crit = {
        "if_scope": "filter",
        "if_up": "1",
        "if_include": "Six\nManagement",
        "if_exclude": "VRF\n40GE",
        "if_mode": "any",
    }
    page = _plan(web, batch, **crit)[4]
    assert "Guardar esta selección como política reutilizable" in page
    saved = web.post(
        f"/m/discovery/bulk/{batch}/review/save-policy",
        data={
            "csrf_token": csrf_from(page),
            **CAP,
            **crit,
            "policy_name": "zt-if uplinks UP",
            "bind": "1",
        },
    )
    assert saved.status_code == 303
    assert "if_saved" in saved.headers["location"]

    async def read() -> tuple[dict[str, object], int]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                pol = (
                    await db.execute(
                        select(MonitoringPolicy).where(MonitoringPolicy.name == "zt-if uplinks UP")
                    )
                ).scalar_one()
                rules = await mp.rules_of(db, pol.id)
                bound = (
                    await db.execute(
                        select(func.count())
                        .select_from(MonitoringPolicyBinding)
                        .where(
                            MonitoringPolicyBinding.policy_id == pol.id,
                            MonitoringPolicyBinding.scope_type == "lote",
                        )
                    )
                ).scalar_one()
                (rule,) = [r for r in rules if r.category == "interfaces"]
                return rule.match.model_dump(exclude_defaults=True), int(bound)
        finally:
            await engine.dispose()

    match, bound = run(read())
    assert match["only_up"] is True
    assert match["alias_include"] == ["Six", "Management"]
    assert match["alias_exclude"] == ["VRF", "40GE"]
    assert match["only"] == ["estado"]
    assert bound == 1  # it follows the batch's re-discoveries
    dup = web.post(
        f"/m/discovery/bulk/{batch}/review/save-policy",
        data={"csrf_token": csrf_from(page), **CAP, **crit, "policy_name": "zt-if uplinks UP"},
    )
    assert "if_error" in dup.headers["location"]  # the name is taken


async def _site_id(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (
                    await db.execute(select(Site.id).where(Site.name == f"{PREFIX}Sitio if"))
                ).scalar_one()
            )
    finally:
        await engine.dispose()


def test_a_rediscovery_keeps_what_was_activated_and_the_operators_exceptions(
    lab, settings: Settings
) -> None:  # type: ignore[no-untyped-def]
    web, token, batch = lab
    crit = {"if_scope": "filter", "if_up": "1"}
    _apply(web, token, batch, **crit)
    before = run(_state(settings, "if.oper_status"))
    run(_fall_one(settings))  # one activated interface fell (flag and sample)

    async def switch_off() -> tuple[str, str]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                row = (
                    await db.execute(
                        select(MonitoredItem, CatalogItem)
                        .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                        .where(
                            CatalogItem.metric_key == "if.oper_status",
                            MonitoredItem.enabled.is_(True),
                        )
                        .order_by(CatalogItem.id.desc())
                        .limit(1)
                    )
                ).first()
                assert row is not None
                row[0].enabled = False
                await db.commit()
                node = await db.get(Node, row[1].node_id)
                assert node is not None
                return str(node.mgmt_ip), str(row[1].instance)
        finally:
            await engine.dispose()

    off = run(switch_off())
    run(_queue_discovery(settings, run(_site_id(settings))))  # the discovery runs again
    drain(settings)
    after = run(_state(settings, "if.oper_status"))
    assert {(ip, i) for ip, i, _e in after} == {
        (ip, i) for ip, i, _e in before
    }  # nothing lost, nothing added
    assert [e for ip, i, e in after if (ip, i) == off] == [False]  # the exception is still there
    assert sum(1 for _ip, _i, e in after if e) == len(before) - 1  # the rest, activated, stay on
    assert (
        len(run(_state(settings, "if.in_octets"))) == 0
    )  # a re-discovery activates nothing by itself
