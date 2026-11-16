"""Piece C2: defining an item read from a CLI command on the node page. Synthetic data
(198.18.248.0/24, POP TXK01); the live command run is faked, nothing touches a device."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.cli import service as cli_service

MODULES = load_modules(["about", "snmp", "discovery", "cli"])
OUT = "TOTAL: 2 Session(s) Found.\n"


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico == "TXK01")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico == "TXK01"))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings, profile: str | None) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="h", nemonico="TXK01", tipo="POP")
            db.add(site)
            await db.flush()
            node = Node(mgmt_ip="198.18.248.1", role="otro", site_id=site.id, profile_id=profile)
            db.add(node)
            await db.commit()
            return int(node.id)
    finally:
        await engine.dispose()


async def _cli_items(settings: Settings, node_id: int) -> list[tuple[str, str, bool]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(CatalogItem, MonitoredItem.id)
                .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
                .where(CatalogItem.node_id == node_id, CatalogItem.origin == "custom")
            )
            return [(c.metric_key, c.oid, m is not None) for c, m in rows.all()]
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


FORM = {
    "name": "LDP total",
    "cli_key": "mpls_ldp_session",
    "regex": r"TOTAL:\s+(\d+)",
    "mode": "valor",
    "value_type": "gauge",
    "interval_s": "300",
}


def test_define_test_and_save_a_command_item(
    web: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    node = run(_seed(settings, "huawei-vrp"))
    csrf = csrf_from(web.get(f"/inventory/nodes/{node}").text)
    frag = web.get(f"/m/discovery/fragments/node/{node}/monitor").text
    assert "Ítem por comando CLI" in frag
    assert 'value="mpls_ldp_session"' in frag
    # the LLDP collector's command is for the discovery (and the console): an item is not offered it
    assert 'value="lldp_neighbors"' not in frag

    ran: list[list[str]] = []

    async def fake_run(db, st, nd, spec, keys, **kw):  # type: ignore[no-untyped-def]
        ran.append(list(keys))
        return [cli_service.CommandResult(k, k, True, OUT) for k in keys]

    monkeypatch.setattr(cli_service, "run_commands", fake_run)
    data = {"csrf_token": csrf, **FORM}
    pasted = web.post(
        f"/m/discovery/nodes/{node}/items/cli/test", data={**data, "sample_output": OUT}
    )
    assert "Extrae «2.0»" in pasted.text
    assert ran == []  # a pasted output never touches the device
    live = web.post(f"/m/discovery/nodes/{node}/items/cli/test", data=data)
    assert "Extrae «2.0»" in live.text
    assert ran == [["mpls_ldp_session"]]
    nothing = web.post(
        f"/m/discovery/nodes/{node}/items/cli/test",
        data={**data, "regex": r"NOPE(\d+)", "sample_output": OUT},
    )
    assert "no encontró nada" in nothing.text

    saved = web.post(f"/m/discovery/nodes/{node}/items/cli", data=data)
    assert "agregado y en monitoreo" in saved.text
    assert run(_cli_items(settings, node)) == [("custom.ldp_total", "", True)]
    again = web.post(f"/m/discovery/nodes/{node}/items/cli", data=data)
    assert "ya tiene un ítem" in again.text


def test_commands_outside_the_list_and_bad_input_are_refused(
    web: TestClient, settings: Settings
) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    node = run(_seed(settings, "huawei-vrp"))
    csrf = csrf_from(web.get(f"/inventory/nodes/{node}").text)
    for bad, msg in (
        ({"cli_key": "reboot"}, "no está en la lista permitida"),
        ({"cli_key": "rm -rf /"}, "no está en la lista permitida"),
        ({"interval_s": "60"}, "intervalo"),
        ({"regex": "(a+)+$"}, "tardar demasiado"),
    ):
        r = web.post(
            f"/m/discovery/nodes/{node}/items/cli", data={"csrf_token": csrf, **FORM, **bad}
        )
        assert msg in r.text, bad
    assert run(_cli_items(settings, node)) == []


def test_a_node_without_command_list_says_so(web: TestClient, settings: Settings) -> None:
    login(web, make_user(settings, UserRole.ADMIN))
    node = run(_seed(settings, None))
    assert (
        "no tiene comandos CLI permitidos"
        in web.get(f"/m/discovery/fragments/node/{node}/monitor").text
    )
