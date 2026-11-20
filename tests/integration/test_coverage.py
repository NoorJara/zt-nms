"""Audit #5: a healthy shard does not hide a dead one, and a node with only CLI items is not
covered by the SNMP poller. Synthetic nodes 198.18.249.x, POP TXQ01."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import coverage
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, PollerCycle, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.discovery.status import poller_covered_nodes

MODULES = load_modules(["about", "snmp", "discovery", "selfhealth"])
SHARDS = ("0/2", "1/2")


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico == "TXQ01")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico == "TXQ01"))
            await db.execute(delete(PollerCycle).where(PollerCycle.shard.in_(SHARDS)))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> dict[str, int]:
    """Four nodes with a recent valid SNMP item (two per shard) and one with only a CLI item."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="q", nemonico="TXQ01")
            db.add(site)
            await db.flush()
            by_shard: dict[int, list[int]] = {0: [], 1: []}
            n = 0
            while min(len(v) for v in by_shard.values()) < 1:
                n += 1
                node = Node(
                    mgmt_ip=f"198.18.249.{n}", role="otro", site_id=site.id, mon_status="up"
                )
                db.add(node)
                await db.flush()
                by_shard[node.id % 2].append(node.id)
                db.add(CatalogItem(node_id=node.id, category="x", metric_key="cpu.usage",
                                   instance="", oid="1.3.6.1.4.1.9999.1", value_type="gauge",
                                   suggested_interval_s=60, attrs={}))  # fmt: skip
            await db.flush()
            for (item,) in (
                await db.execute(
                    select(CatalogItem).where(CatalogItem.node_id.in_(by_shard[0] + by_shard[1]))
                )
            ).all():
                db.add(MonitoredItem(catalog_item_id=item.id, interval_s=60, enabled=True,
                                     origin="auto", last_polled_at=text("now()")))  # fmt: skip
            # a node with only a CLI item, on shard 0
            while True:
                n += 1
                cli = Node(mgmt_ip=f"198.18.249.{n}", role="otro", site_id=site.id, mon_status="up")
                db.add(cli)
                await db.flush()
                if cli.id % 2 == 0:
                    break
            ci = CatalogItem(node_id=cli.id, category="custom", metric_key="cli.x", instance="",
                             oid="", value_type="gauge", suggested_interval_s=300,
                             attrs={"source": "cli"}, origin="custom")  # fmt: skip
            db.add(ci)
            await db.flush()
            db.add(MonitoredItem(catalog_item_id=ci.id, interval_s=300, enabled=True,
                                 origin="auto", last_polled_at=text("now()")))  # fmt: skip
            # shard 0/2 reports now; shard 1/2 reported an hour ago (its poller is down)
            db.add(PollerCycle(shard="0/2", nodes=1, items=1, samples=1, errors=0,
                               duration_ms=1, lag_s=0))  # fmt: skip
            db.add(PollerCycle(shard="1/2", nodes=1, items=1, samples=1, errors=0,
                               duration_ms=1, lag_s=0))  # fmt: skip
            await db.flush()
            await db.execute(text("UPDATE poller_cycle SET at = now() - interval '1 hour' "
                                  "WHERE shard = '1/2'"))  # fmt: skip
            await db.commit()
            return {"s0": by_shard[0][0], "s1": by_shard[1][0], "cli": cli.id}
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


async def _states(settings: Settings, ids: dict[str, int]) -> tuple[dict[str, str], set[int]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            cov = await coverage.of_nodes(db, list(ids.values()))
            return {k: cov[v].state for k, v in ids.items()}, await poller_covered_nodes(db)
    finally:
        await engine.dispose()


def test_a_healthy_shard_does_not_hide_a_dead_one(web: TestClient, settings: Settings) -> None:
    ids = run(_seed(settings))
    states, covered = run(_states(settings, ids))
    assert states["s0"] == "ok"  # its shard reports and it was read just now
    assert states["s1"] == "collector_down"  # shard 1/2 is silent: «some cycle» is not enough
    assert states["cli"] == "cli_only"  # only a command item: the SNMP poller does not cover it
    assert ids["s0"] in covered
    assert ids["s1"] not in covered  # the fallback status check keeps covering it
    assert ids["cli"] not in covered


def test_the_interface_and_the_api_tell_the_situations_apart(
    web: TestClient, settings: Settings
) -> None:
    ids = run(_seed(settings))
    login(web, make_user(settings, UserRole.VIEWER))
    page = web.get("/inventory/nodes?site=" + str(run(_site_id(settings)))).text
    assert "recolector caído" in page  # the node of the dead shard says so next to its status
    assert "solo ítems CLI" in page  # a node the SNMP poller does not cover says so too
    assert "al día" not in page  # while the healthy ones add no noise to the list
    frag = web.get(f"/inventory/nodes/{ids['s1']}/status").text
    assert "Cobertura" in frag
    assert "recolector caído" in frag
    ok = web.get(f"/inventory/nodes/{ids['s0']}/status").text
    assert "al día" in ok
    api = web.get("/api/v1/system/health")
    assert api.status_code == 503  # visible from outside the stack
    body = api.json()
    assert body["coverage"]["shards"] == {
        "expected": 2,
        "alive": [0],
        "dead": [1],
        "never_reported": [],
    }
    assert body["coverage"]["nodes"]["collector_down"] >= 1
    assert body["subsystems"]["coverage"]["status"] == "degraded"


async def _site_id(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (await db.execute(select(Site.id).where(Site.nemonico == "TXQ01"))).scalar_one()
            )
    finally:
        await engine.dispose()


def test_paused_optional_items_do_not_replace_reachability_checks(
    web: TestClient, settings: Settings
) -> None:
    from datetime import UTC, datetime

    from ztnms.core import policy as pol

    ids = run(_seed(settings))

    async def check() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await pol.save_policy(
                    db,
                    pol.Scope.NODE,
                    {"poll_window": "5 22:00-06:00 America/Santiago"},
                    user_id=None,
                    node_id=ids["s0"],
                )
                closed = datetime(2026, 1, 24, 0, tzinfo=UTC)
                opened = datetime(2026, 1, 24, 2, tzinfo=UTC)
                assert ids["s0"] not in await poller_covered_nodes(db, now=closed)
                assert ids["s0"] in await poller_covered_nodes(db, now=opened)
        finally:
            await engine.dispose()

    run(check())
