"""Monitoring policies (M10): the rules hold selectors, never OIDs; preview before confirming;
apply to a node, a selection, a vendor, a POP or a role; bindings; viewers cannot change."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.integration.test_web_discovery import add_node, create_credential, create_site
from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core import monpolicy as mp
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, MonitoringPolicyBinding
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
        yield c
    cleanup(settings)


async def _count(settings: Settings, node: int, origin: str | None = None) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            stmt = (
                select(func.count())
                .select_from(MonitoredItem)
                .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                .where(CatalogItem.node_id == node)
            )
            if origin:
                stmt = stmt.where(MonitoredItem.origin == origin)
            return int((await db.execute(stmt)).scalar_one())
    finally:
        await engine.dispose()


async def _bindings(settings: Settings, policy_id: int) -> list[tuple[str, str]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(MonitoringPolicyBinding.scope_type, MonitoringPolicyBinding.scope_value)
                .where(MonitoringPolicyBinding.policy_id == policy_id)
            )  # fmt: skip
            return [(a, b) for a, b in rows]
    finally:
        await engine.dispose()


def test_rules_are_closed_selectors_never_oids_or_metrics() -> None:
    assert set(mp.Match.model_fields) == {
        "select", "only", "only_up", "only_traffic", "only_physical", "only_values",
        # interfaces by their description (ifAlias): free TEXT to look for, never an OID or a metric
        "alias_include", "alias_exclude", "alias_mode", "alias_empty",
    }  # fmt: skip
    # «only» names options of the CLOSED vocabulary (core/expected.py), never metrics or OIDs
    assert mp.parse_match({"only": ["cpu", "ram"]}).only == ["cpu", "ram"]
    with pytest.raises(mp.MonPolicyError):
        mp.parse_match({"only": ["cpu.usage"]})
    with pytest.raises(mp.MonPolicyError):
        mp.parse_match({"only": ["1.3.6.1.2.1.25.3.3.1.2"]})
    with pytest.raises(mp.MonPolicyError):
        mp.parse_match({"oid": "1.3.6.1.2.1.2.2"})  # no OIDs in a policy (ADR-024)
    with pytest.raises(mp.MonPolicyError):
        mp.parse_match({"metric": "if.in_octets"})
    with pytest.raises(mp.MonPolicyError):
        mp.validate_rules([])  # a policy needs a rule
    with pytest.raises(mp.MonPolicyError):
        mp.validate_rules([{"category": "nope"}])
    with pytest.raises(mp.MonPolicyError):
        mp.validate_rules([{"category": "base"}, {"category": "base"}])
    with pytest.raises(mp.MonPolicyError):
        mp.validate_rules([{"category": "base", "interval_s": "5"}])
    rules = mp.validate_rules([{"category": "interfaces", "match": {"only_up": True}}])
    assert rules[0].match.only_up
    assert rules[0].match.select == "recommended"


def test_policies_page_dialog_preview_apply_and_bindings(
    web: TestClient, settings: Settings
) -> None:
    admin = login(web, make_user(settings, UserRole.ADMIN))
    cred = create_credential(web, admin, f"{PREFIX}mpc", version="v2c", community="zt-huawei")
    site = create_site(web, admin, f"{PREFIX}Sitio política", cred)
    node = add_node(web, admin, "172.31.10.22", site, None)
    before = run(_count(settings, node))

    # create: a rule with an invalid interval and then a valid policy
    bad = web.post(
        "/policies",
        data={"csrf_token": admin, "name": f"{PREFIX}p1", "use_base": "1", "interval_base": "5"},
    )
    assert bad.status_code == 400
    assert "Intervalo inválido" in bad.text
    noname = web.post("/policies", data={"csrf_token": admin, "name": "", "use_base": "1"})
    assert noname.status_code == 400
    ok = web.post(
        "/policies",
        data={
            "csrf_token": admin,
            "name": f"{PREFIX}p1",
            "description": "todo lo recomendado y UP",
            "use_interfaces": "1",
            "select_interfaces": "all",
            "only_up_interfaces": "1",
            "use_mpls": "1",
            "interval_mpls": "120",
        },
    )
    assert ok.status_code == 303, ok.text
    dup = web.post("/policies", data={"csrf_token": admin, "name": f"{PREFIX}p1", "use_base": "1"})
    assert dup.status_code == 400  # unique name
    page = web.get("/policies").text
    assert f"{PREFIX}p1" in page
    assert "Interfaces" in page
    pid = int(re.search(r"/policies/(\d+)/edit", page).group(1))  # type: ignore[union-attr]
    assert "checked" in web.get(f"/policies/{pid}/edit").text

    # the dialog (HTMX fragment) and the preview: nothing is activated yet
    dialog = web.get(
        f"/policies/apply?scope_type=node&scope_value={node}&back=/inventory/nodes/{node}/catalog"
    )
    assert dialog.status_code == 200
    assert f"{PREFIX}p1" in dialog.text
    assert "/policies/preview" in dialog.text
    prev = web.get(f"/policies/preview?policy_id={pid}&scope_type=node&scope_value={node}")
    assert prev.status_code == 200
    n_prev = int(re.search(r"<strong>(\d+)</strong> ítem", prev.text).group(1))  # type: ignore[union-attr]
    assert n_prev > 0
    assert run(_count(settings, node)) == before  # a preview changes nothing
    assert "Elija una política" in web.get("/policies/preview?scope_type=node&scope_value=1").text

    # confirm: exactly what the preview said, with the policy's origin; a second apply is a no-op
    r = web.post(
        "/policies/apply",
        data={
            "csrf_token": admin,
            "policy_id": str(pid),
            "scope_type": "node",
            "scope_value": str(node),
            "save_binding": "1",
            "back": f"/inventory/nodes/{node}/catalog",
        },
    )
    assert r.status_code == 303
    assert f"saved={n_prev}" in r.headers["location"]
    assert run(_count(settings, node, "policy")) == n_prev
    again = web.get(f"/policies/preview?policy_id={pid}&scope_type=node&scope_value={node}").text
    assert "<strong>0</strong> ítem" in again
    assert run(_bindings(settings, pid)) == [("node", str(node))]

    # a vendor scope covers the node too; a role and a POP scope as well; an unknown one is a 400
    for scope, value in (("vendor", "huawei"), ("pop", str(site)), ("role", "PE")):
        d = web.get(f"/policies/preview?policy_id={pid}&scope_type={scope}&scope_value={value}")
        assert d.status_code == 200, (scope, d.text)
        assert "nodo(s)" in d.text
    assert web.get("/policies/apply?scope_type=galaxy&scope_value=x").status_code == 400
    multi = web.get(f"/policies/preview?policy_id={pid}&scope_type=nodes&node_ids={node}")
    assert "en 1 nodo(s)" in multi.text

    # an operator may apply but a viewer may not even open the dialog
    web.cookies.clear()
    viewer = login(web, make_user(settings, UserRole.VIEWER))
    assert web.get("/policies").status_code == 200
    assert web.get("/policies/new").status_code == 403
    assert web.get("/policies/apply?scope_type=node&scope_value=1").status_code == 403
    denied = web.post("/policies/apply", data={"csrf_token": viewer, "policy_id": str(pid)})
    assert denied.status_code == 403
    web.cookies.clear()
    admin = login(web, make_user(settings, UserRole.ADMIN))

    # the entry points: node catalog, node list (checkboxes) and POP list
    assert "Aplicar política" in web.get(f"/inventory/nodes/{node}/catalog").text
    nodes_page = web.get("/inventory/nodes").text
    assert 'class="node-pick"' in nodes_page
    assert "Aplicar política a los seleccionados" in nodes_page
    assert "Aplicar política" in web.get("/inventory/pops").text

    # unbind and delete: what was activated stays
    page = web.get("/policies").text
    bid = re.search(rf"/policies/{pid}/bindings/(\d+)/delete", page)
    assert bid
    assert (
        web.post(
            f"/policies/{pid}/bindings/{bid.group(1)}/delete", data={"csrf_token": admin}
        ).status_code
        == 303
    )
    assert run(_bindings(settings, pid)) == []
    assert web.post(f"/policies/{pid}/delete", data={"csrf_token": admin}).status_code == 303
    assert run(_count(settings, node, "policy")) == n_prev
    assert web.post("/policies/999999/delete", data={"csrf_token": admin}).status_code == 404


def test_a_policy_never_touches_what_the_operator_turned_off(
    web: TestClient, settings: Settings
) -> None:
    admin = login(web, make_user(settings, UserRole.ADMIN))
    cred = create_credential(web, admin, f"{PREFIX}mpd", version="v2c", community="zt-huawei")
    site = create_site(web, admin, f"{PREFIX}Sitio política 2", cred)
    node = add_node(web, admin, "172.31.10.22", site, None)
    # the operator turns the whole base category off by hand...
    web.post(f"/inventory/nodes/{node}/catalog/base", data={"csrf_token": admin, "action": "none"})
    html = web.get(f"/inventory/nodes/{node}/catalog?category=base").text
    section = re.search(r'<details class="cat" id="cat-base".*?</details>', html, re.S)
    assert section
    shown = re.findall(r'name="shown" value="(\d+)"', section.group(0))
    web.post(
        f"/inventory/nodes/{node}/catalog/base",
        data={"csrf_token": admin, "action": "all", "shown": shown},
    )
    web.post(
        f"/inventory/nodes/{node}/catalog/base",
        data={"csrf_token": admin, "action": "none", "shown": shown},
    )
    total = run(_count(settings, node))
    # ...then applies a policy that would select them all: nothing changes
    web.post(
        "/policies",
        data={"csrf_token": admin, "name": f"{PREFIX}p2", "use_base": "1", "select_base": "all"},
    )
    pid = int(re.search(r"/policies/(\d+)/edit", web.get("/policies").text).group(1))  # type: ignore[union-attr]
    web.post(
        "/policies/apply",
        data={
            "csrf_token": admin,
            "policy_id": str(pid),
            "scope_type": "node",
            "scope_value": str(node),
        },
    )
    assert run(_count(settings, node)) == total
