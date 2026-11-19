"""Node policy, simple editing: one yes/no per Discovery item with the EFFECTIVE value, saved at
once as an override of THIS node (never a site/role/global change), «volver a heredar» as a separate
action, numbers the same way, and a bulk «activar/desactivar un ítem» with a preview."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AuditLog, MonitoringPolicy, Policy
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
        yield c
    cleanup(settings)


async def _nodes(settings: Settings, count: int) -> tuple[int, list[int]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name=f"{PREFIX}np site")
            await pops.apply_fields(db, site, nemonico="TNP01")
            ids = []
            for i in range(count):
                node = await inv.create_node(
                    db, mgmt_ip=f"198.18.210.{i + 1}", site_id=site.id,
                    role=inv.NodeRole.OTHER, snmp_credential_id=None,
                )  # fmt: skip
                ids.append(node.id)
            await db.commit()
            return site.id, ids
    finally:
        await engine.dispose()


async def _node_settings(settings: Settings, node: int) -> dict[str, object] | None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            row = (
                await db.execute(select(Policy).where(Policy.node_id == node))
            ).scalar_one_or_none()
            return dict(row.settings) if row else None
    finally:
        await engine.dispose()


async def _shared_policies(settings: Settings) -> list[tuple[str, int | None, str | None, str]]:
    """Every policy that is not a node's: they must never change here."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = (await db.execute(select(Policy).where(Policy.scope != "node"))).scalars()
            return sorted(
                (r.scope, r.site_id, r.role, str(sorted(r.settings.items()))) for r in rows
            )
    finally:
        await engine.dispose()


async def _count(settings: Settings, model: type) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return len(list((await db.execute(select(model))).scalars()))
    finally:
        await engine.dispose()


def _set(web: TestClient, token: str, node: int, name: str, *values: str) -> str:
    r = web.post(
        f"/inventory/policies/node/{node}/field/{name}",
        data={"csrf_token": token, "value": list(values)},
    )
    assert r.status_code == 200, r.text
    return r.text


def test_the_screen_is_a_yes_no_per_item_with_the_effective_value(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    site, (node,) = run(_nodes(settings, 1))
    # the site turns optics off: that is what the node inherits (the effective value)
    r = web.post(
        f"/inventory/policies/site/{site}",
        data={"csrf_token": token, "discover_optics": "off"},
    )
    assert r.status_code == 303
    html = web.get(f"/inventory/policies/node/{node}").text
    assert 'type="checkbox"' in html
    assert '<option value="inherit">' not in html  # no third option (heredar / sí / no)
    assert "heredado de: la política del sitio" in html  # optics: from the site
    assert "heredado de: de fábrica" in html  # the rest
    optics = re.search(r'id="row-discover_optics".*?</div>', html, re.S).group(0)  # type: ignore[union-attr]
    assert "checked" not in optics  # effective value: off
    base = re.search(r'id="row-discover_base".*?</div>', html, re.S).group(0)  # type: ignore[union-attr]
    assert "checked" in base  # effective value: on
    # the help lines in plain language, one per section
    for text in ("Discovery: qué se revisa", "Frecuencias:", "Catálogo:", "Presupuesto:"):
        assert text in html
    assert "Volver a heredar" not in html  # nothing overridden yet


def test_a_checkbox_saves_a_node_override_and_nothing_else(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    site, (node,) = run(_nodes(settings, 1))
    web.post(
        f"/inventory/policies/site/{site}", data={"csrf_token": token, "discover_optics": "off"}
    )
    web.post(
        "/inventory/policies/global/all", data={"csrf_token": token, "discovery_parallel": "2"}
    )
    shared_before = run(_shared_policies(settings))

    row = _set(web, token, node, "discover_optics", "off", "on")  # hidden "off" + checked box
    assert run(_node_settings(settings, node)) == {"discover_optics": True}
    assert "propio de este nodo" in row
    assert "Volver a heredar" in row  # a separate link, not a third option
    assert "checked" in row
    row = _set(web, token, node, "discover_mpls", "off")  # only the hidden one: unchecked
    assert run(_node_settings(settings, node)) == {"discover_optics": True, "discover_mpls": False}
    assert "checked" not in row
    assert run(_shared_policies(settings)) == shared_before  # site, role and global untouched
    assert "propio de este nodo" in web.get(f"/inventory/policies/node/{node}").text


def test_volver_a_heredar_removes_only_that_override(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    site, (node,) = run(_nodes(settings, 1))
    web.post(
        f"/inventory/policies/site/{site}", data={"csrf_token": token, "discover_optics": "off"}
    )
    _set(web, token, node, "discover_optics", "off", "on")
    _set(web, token, node, "discover_mpls", "off")
    r = web.post(
        f"/inventory/policies/node/{node}/field/discover_optics/reset", data={"csrf_token": token}
    )
    assert r.status_code == 200
    assert "heredado de: la política del sitio" in r.text  # back to the site's value (off)
    assert "Volver a heredar" not in r.text
    assert "checked" not in r.text
    assert run(_node_settings(settings, node)) == {"discover_mpls": False}
    web.post(
        f"/inventory/policies/node/{node}/field/discover_mpls/reset", data={"csrf_token": token}
    )
    assert run(_node_settings(settings, node)) is None  # nothing left: the row is gone


def test_numbers_are_overrides_too_and_wrong_ones_are_explained(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    _site, (node,) = run(_nodes(settings, 1))
    page = web.get(f"/inventory/policies/node/{node}").text
    assert (
        'name="value" inputmode="decimal" value="300"' in page
    )  # the effective interval, editable
    row = _set(web, token, node, "interval_base_s", "120")
    assert run(_node_settings(settings, node)) == {"interval_base_s": 120}
    assert 'value="120"' in row
    assert "Usar el de la política" in row
    bad = _set(web, token, node, "interval_base_s", "1")  # below the minimum
    assert "Política inválida" in bad
    assert run(_node_settings(settings, node)) == {"interval_base_s": 120}  # untouched
    junk = _set(web, token, node, "rediscovery_hours", "abc")
    assert "Valor numérico inválido" in junk
    assert run(_node_settings(settings, node)) == {"interval_base_s": 120}
    _set(web, token, node, "interval_base_s", "")  # an empty number = go back to inheriting
    assert run(_node_settings(settings, node)) is None
    mode = _set(web, token, node, "catalog_mode", "ask")
    assert "propio de este nodo" in mode
    assert run(_node_settings(settings, node)) == {"catalog_mode": "ask"}
    assert "Política inválida" in _set(web, token, node, "catalog_mode", "nope")


def test_only_node_policy_fields_can_be_edited_this_way(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    site, (node,) = run(_nodes(settings, 1))
    r = web.post(
        f"/inventory/policies/site/{site}/field/discover_optics",
        data={"csrf_token": token, "value": "off"},
    )
    assert r.status_code == 404
    for name in ("snmp_credential_id", "cli_method", "nope"):  # access fields live elsewhere
        r = web.post(
            f"/inventory/policies/node/{node}/field/{name}",
            data={"csrf_token": token, "value": "x"},
        )
        assert r.status_code == 404
    assert run(_node_settings(settings, node)) is None


def test_the_budget_keeps_its_own_form_and_does_not_touch_other_overrides(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    _site, (node,) = run(_nodes(settings, 1))
    _set(web, token, node, "discover_optics", "off")
    r = web.post(
        f"/inventory/policies/node/{node}/budget",
        data={"csrf_token": token, "discovery_max_pdus": "500", "snmp_retries": "1"},
    )
    assert r.status_code == 303
    assert run(_node_settings(settings, node)) == {
        "discover_optics": False, "discovery_max_pdus": 500, "snmp_retries": 1,
    }  # fmt: skip
    web.post(f"/inventory/policies/node/{node}/budget", data={"csrf_token": token})
    assert run(_node_settings(settings, node)) == {"discover_optics": False}  # empty = inherit
    bad = web.post(
        f"/inventory/policies/node/{node}/budget",
        data={"csrf_token": token, "discovery_max_pdus": "1"},
    )
    assert bad.status_code == 400
    assert "Política inválida" in bad.text


def test_bulk_activate_deactivate_with_a_preview_and_no_saved_policy(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    site, (a, b, c) = run(_nodes(settings, 3))
    web.post(
        f"/inventory/policies/site/{site}", data={"csrf_token": token, "discover_optics": "off"}
    )
    _set(web, token, b, "discover_mpls", "off")  # b is already overridden to off for mpls
    shared = run(_shared_policies(settings))
    saved_policies = run(_count(settings, MonitoringPolicy))

    # the list shows the control (admin) with the Discovery items
    lst = web.get("/inventory/nodes").text
    assert "Activar/desactivar un ítem en los seleccionados" in lst
    assert 'value="discover_mpls"' in lst
    # preview: nothing is written
    prev = web.get(
        "/policies/node-item/preview",
        params={"item": "discover_mpls", "value": "off", "node_ids": [a, b, c]},
    )
    assert prev.status_code == 200
    assert "<strong>2</strong> de 3 nodo(s) cambiarán" in prev.text  # a and c; b already has it
    assert "en <strong>2</strong> cambia el valor efectivo" in prev.text
    assert "1 ya tenían esa anulación" in prev.text
    assert "Confirmar" in prev.text
    assert run(_node_settings(settings, a)) is None
    # optics are off by the site: turning them off changes nothing effective but is stored
    same = web.get(
        "/policies/node-item/preview",
        params={"item": "discover_optics", "value": "off", "node_ids": [a, c]},
    )
    assert "en <strong>0</strong> cambia el valor efectivo" in same.text
    assert "2 ya valía eso por herencia" in same.text or "en 2 ya valía" in same.text
    # nothing selected / bad item
    assert (
        "No hay nodos seleccionados"
        in web.get(
            "/policies/node-item/preview", params={"item": "discover_mpls", "value": "on"}
        ).text
    )
    assert (
        web.get(
            "/policies/node-item/preview",
            params={"item": "snmp_retries", "value": "on", "node_ids": [a]},
        ).status_code
        == 400
    )
    # apply
    r = web.post(
        "/policies/node-item/apply",
        data={"csrf_token": token, "item": "discover_mpls", "value": "off", "node_ids": [a, b, c]},
    )
    assert r.status_code == 303
    assert "override_applied=2" in r.headers["location"]
    for node in (a, b, c):
        assert run(_node_settings(settings, node)) is not None
        assert run(_node_settings(settings, node)).get("discover_mpls") is False  # type: ignore[union-attr]
    assert run(_shared_policies(settings)) == shared  # no site/role/global policy touched
    assert run(_count(settings, MonitoringPolicy)) == saved_policies  # no saved monitoring policy
    # a second apply does nothing
    again = web.post(
        "/policies/node-item/apply",
        data={"csrf_token": token, "item": "discover_mpls", "value": "off", "node_ids": [a, b, c]},
    )
    assert "override_applied=0" in again.headers["location"]
    # the opposite action on one node only changes that node
    web.post(
        "/policies/node-item/apply",
        data={"csrf_token": token, "item": "discover_mpls", "value": "on", "node_ids": [a]},
    )
    assert run(_node_settings(settings, a)) == {"discover_mpls": True}
    assert run(_node_settings(settings, b)) == {"discover_mpls": False}


def test_permissions_and_the_audit_of_every_write(web: TestClient, settings: Settings) -> None:
    admin = make_user(settings, UserRole.ADMIN)
    token = login(web, admin)
    _site, (node,) = run(_nodes(settings, 1))
    _set(web, token, node, "discover_optics", "off")
    _set(web, token, node, "interval_base_s", "90")
    web.post(
        f"/inventory/policies/node/{node}/field/discover_optics/reset", data={"csrf_token": token}
    )
    web.post(
        f"/inventory/policies/node/{node}/budget", data={"csrf_token": token, "snmp_retries": "1"}
    )
    web.post(
        "/policies/node-item/apply",
        data={"csrf_token": token, "item": "discover_lldp", "value": "off", "node_ids": [node]},
    )

    async def actions() -> list[str]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                rows = await db.execute(
                    select(AuditLog).where(AuditLog.action.like("policy.node_%"))
                )
                return sorted({r.action for r in rows.scalars()})
        finally:
            await engine.dispose()

    assert run(actions()) == [
        "policy.node_budget",
        "policy.node_bulk",
        "policy.node_reset",
        "policy.node_set",
    ]
    web.post("/logout", data={"csrf_token": token})
    # an operator may not override a node's policy, nor see the bulk control
    op_token = login(web, make_user(settings, UserRole.OPERATOR, tag="npop"))
    assert web.get(f"/inventory/policies/node/{node}").status_code == 403
    assert (
        web.post(
            f"/inventory/policies/node/{node}/field/discover_optics",
            data={"csrf_token": op_token, "value": "off"},
        ).status_code
        == 403
    )
    assert (
        web.post(
            "/policies/node-item/apply",
            data={
                "csrf_token": op_token,
                "item": "discover_mpls",
                "value": "off",
                "node_ids": [node],
            },
        ).status_code
        == 403
    )
    assert "Activar/desactivar un ítem" not in web.get("/inventory/nodes").text
