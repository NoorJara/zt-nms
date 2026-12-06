"""The main flow against the lab: add, discover, the operator chooses, nothing else turns itself
on, and later discoveries keep the name and the choice. Synthetic node 172.31.10.18 (two BGP
neighbours)."""

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.test_web_discovery import create_credential, create_site
from tests.integration.webtools import (
    PREFIX,
    cleanup,
    client_for,
    drain,
    login,
    make_user,
    nemo_of,
    run,
)
from ztnms.core import monitor_choice
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

IP = "172.31.10.18"


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
        yield c
    cleanup(settings)


def _db(settings: Settings, node_id: int):
    async def read():
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                node = await db.get(Node, node_id)
                assert node is not None
                items = (
                    await db.execute(
                        select(CatalogItem.id, CatalogItem.instance, MonitoredItem.enabled)
                        .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
                        .where(CatalogItem.node_id == node_id, CatalogItem.gone_at.is_(None))
                        .order_by(CatalogItem.instance)
                    )
                ).all()
                return node.display_name, dict(node.attrs or {}), items

        finally:
            await engine.dispose()

    return run(read())


def _add(web: TestClient, settings: Settings, **extra: str) -> tuple[int, str, str]:
    token = login(web, make_user(settings, UserRole.ADMIN))
    cred = create_credential(web, token, f"{PREFIX}perfil", version="v2c", community="zt-huawei")
    site = create_site(web, token, f"{PREFIX}Elegir")
    web.cookies.clear()
    token = login(web, make_user(settings, UserRole.OPERATOR))
    r = web.post(
        "/m/discovery/nodes/new",
        data={
            "csrf_token": token,
            "mgmt_ip": IP,
            "pop": nemo_of(site),
            "snmp_credential_id": str(cred),
            "display_name": "ROUTER-ELEGIR",
            **extra,
        },
    )
    assert r.status_code == 303, r.text
    found = re.search(r"/inventory/nodes/(\d+)(.*)", r.headers["location"])
    assert found
    drain()
    return int(found.group(1)), found.group(2), token


def test_operator_chooses_and_the_choice_survives(web: TestClient, settings: Settings) -> None:
    node_id, where, token = _add(web, settings)
    assert where == "/catalog?added=1"
    name, attrs, items = _db(settings, node_id)
    assert name == "ROUTER-ELEGIR"
    assert monitor_choice.is_manual(attrs)
    assert [(i, on) for _id, i, on in items] == [("192.0.2.2", None), ("192.0.2.4", None)]
    page = web.get(f"/inventory/nodes/{node_id}/catalog").text
    assert "Vecino BGP 192.0.2.2" in page
    assert "Elegir entre 2 ítems" in page
    assert "activaría 2 ítems" in page  # the inherited «recommended» is shown, not applied

    first = items[0][0]
    form = {"csrf_token": token, "shown": [str(i[0]) for i in items], "item": [str(first)]}
    confirm = web.post(f"/inventory/nodes/{node_id}/selection/review", data=form)
    assert "Activar monitoreo de 1 ítem<" in confirm.text
    assert all(on is None for _i, _n, on in _db(settings, node_id)[2])  # review writes nothing

    chosen = {"csrf_token": token, "start": [str(first)], f"interval_{first}": "60"}
    for expected in ("applied=1-0-0", "applied=0-0-0"):  # repeating changes nothing
        r = web.post(f"/inventory/nodes/{node_id}/selection/apply", data=chosen)
        assert expected in r.headers["location"]
    page = web.get(f"/inventory/nodes/{node_id}/catalog").text
    assert "esperando primera muestra" in page
    assert "sin seleccionar" in page

    web.post(f"/inventory/nodes/{node_id}/pipeline/retry",
             data={"csrf_token": token, "stage": "all"})  # fmt: skip
    drain()
    name, attrs, after = _db(settings, node_id)
    assert name == "ROUTER-ELEGIR"
    assert monitor_choice.is_manual(attrs)
    assert [on for _i, _n, on in after] == [True, None]

    web.cookies.clear()
    viewer = login(web, make_user(settings, UserRole.VIEWER))
    denied = web.post(f"/inventory/nodes/{node_id}/selection/apply",
                      data={**chosen, "csrf_token": viewer})  # fmt: skip
    assert denied.status_code == 403


def test_inherited_mode_applies_only_when_chosen(web: TestClient, settings: Settings) -> None:
    node_id, _where, _token = _add(web, settings, monitoring="inherited")
    _name, attrs, items = _db(settings, node_id)
    assert not monitor_choice.is_manual(attrs)
    assert [on for _i, _n, on in items] == [True, True]


def test_item_states() -> None:
    now = datetime.now(UTC)
    mon = MonitoredItem(enabled=True, created_at=now)
    assert monitor_choice.item_state(None) == monitor_choice.UNSELECTED
    mon.last_value, mon.last_at = 6.0, now - timedelta(minutes=5)  # from a previous activation
    assert monitor_choice.item_state(mon) == monitor_choice.WAITING
    mon.last_at = now + timedelta(seconds=1)
    assert monitor_choice.item_state(mon) == monitor_choice.MEASURING
    mon.last_error, mon.last_polled_at = "timeout", now + timedelta(seconds=2)
    assert monitor_choice.item_state(mon) == monitor_choice.ERROR
