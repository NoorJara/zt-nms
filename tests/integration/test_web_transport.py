"""M11 / 11.2: the radio category in the catalog and in the monitoring policies.

Runs against the FICTITIOUS lab node 172.31.10.23 (synthetic/ericsson-minilink-ficticio, invented
values; served by zt-lab-snmpsim): it proves the page and the policy handle the new category with
the M10 selectors, not that a real MINI-LINK answers like that.
"""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.integration.test_web_discovery import add_node, create_credential, create_site
from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
        yield c
    cleanup(settings)


def _section(html: str, category: str) -> str:
    m = re.search(rf'<details class="cat" id="cat-{category}".*?</details>', html, re.S)
    assert m, f"no group for {category}"
    return m.group(0)


async def _activated(settings: Settings, node: int) -> list[tuple[str, str, str]]:
    """(category, metric, origin) of what is being monitored on the node."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(CatalogItem.category, CatalogItem.metric_key, MonitoredItem.origin)
                .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
                .where(CatalogItem.node_id == node)
            )  # fmt: skip
            return sorted((a, b, c) for a, b, c in rows)
    finally:
        await engine.dispose()


async def _catalog(settings: Settings, node: int) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(
                select(CatalogItem.category, func.count())
                .where(CatalogItem.node_id == node)
                .group_by(CatalogItem.category)
            )
            return {c: int(n) for c, n in rows}
    finally:
        await engine.dispose()


def test_radio_category_in_catalog_and_policies(web: TestClient, settings: Settings) -> None:
    admin = login(web, make_user(settings, UserRole.ADMIN))
    cred = create_credential(web, admin, f"{PREFIX}tn", version="v2c", community="zt-ericsson")
    site = create_site(web, admin, f"{PREFIX}Sitio radio", cred)
    node = add_node(web, admin, "172.31.10.23", site, None, monitoring="inherited")

    # the catalog shows the radio group, with its counter, the stars and select-all
    assert run(_catalog(settings, node)).get("transport_radio") == 23
    html = web.get(f"/inventory/nodes/{node}/catalog").text
    radio = _section(html, "transport_radio")
    assert "Transporte: radio" in radio
    assert "data-select-all" in radio
    assert "★" in radio
    for metric in ("radio.rx_power", "radio.capacity_actual", "radio.acm_current"):
        assert metric in radio, metric
    assert "ficticio-radio-1" in radio
    from ztnms.web.routes.catalog import ORDER

    assert ORDER.index("transport_radio") < ORDER.index("lldp") == len(ORDER) - 1  # LLDP stays last

    # a policy that selects only the radio category, with the closed selectors (no OIDs, no metrics)
    r = web.post(
        "/policies",
        data={
            "csrf_token": admin,
            "name": f"{PREFIX}radio",
            "use_transport_radio": "1",
            "select_transport_radio": "all",
            "interval_transport_radio": "120",
        },
    )
    assert r.status_code == 303, r.text
    page = web.get("/policies").text
    assert "Transporte: radio" in page
    pid = int(re.search(r"/policies/(\d+)/edit", page).group(1))  # type: ignore[union-attr]
    assert "use_transport_radio" in web.get(f"/policies/{pid}/edit").text

    prev = web.get(f"/policies/preview?policy_id={pid}&scope_type=node&scope_value={node}")
    n = int(re.search(r"<strong>(\d+)</strong> ítem", prev.text).group(1))  # type: ignore[union-attr]
    assert n > 0
    assert all(
        o != "policy" for _c, _m, o in run(_activated(settings, node))
    )  # preview: nothing yet
    r = web.post(
        "/policies/apply",
        data={
            "csrf_token": admin,
            "policy_id": str(pid),
            "scope_type": "node",
            "scope_value": str(node),
            "back": f"/inventory/nodes/{node}/catalog",
        },
    )
    assert r.status_code == 303
    done = [x for x in run(_activated(settings, node)) if x[2] == "policy"]
    assert len(done) == n
    assert {c for c, _m, _o in done} == {"transport_radio"}  # nothing outside the chosen category
    # the recommended items were already started by the catalog itself (ADR-035): the policy adds
    # what was not recommended and never touches what is already monitored
    metrics = {m for _c, m, _o in done}
    assert {"radio.es", "radio.bbe", "radio.temperature", "radio.acm_selected_max"} <= metrics
    # (the Rx of the standby radio was not recommended, so "all" adds it: the selector at work)
    assert "radio.rx_power" in metrics
    auto = {
        m for c, m, o in run(_activated(settings, node)) if c == "transport_radio" and o != "policy"
    }
    assert {"radio.rx_power", "radio.capacity_actual", "radio.acm_current"} <= auto

    # a second apply changes nothing
    again = web.get(f"/policies/preview?policy_id={pid}&scope_type=node&scope_value={node}").text
    assert "<strong>0</strong> ítem" in again
