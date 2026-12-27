# ruff: noqa: E501
"""What the collector makes of real rows about one port: samples and link traps (ADR-098)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from ztnms.core import series
from ztnms.core.db import create_session_factory
from ztnms.core.models import Alert, CatalogItem, MonitoredItem, Node, NodeComponent, Site
from ztnms.modules.alerting import correlation as co
from ztnms.modules.alerting import correlation_gather as gather
from ztnms.modules.alerting import service

PORT = "GigabitEthernet0/9/1"


@pytest.fixture
async def db(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with create_session_factory(engine)() as session:
        yield session
        await session.rollback()  # nothing of this file stays in the test database


async def _port(db: AsyncSession) -> tuple[Node, CatalogItem, MonitoredItem]:
    site = Site(name="zt-port-records", nemonico="ZTPORTREC")
    db.add(site)
    await db.flush()
    node = Node(mgmt_ip="198.18.77.1", sys_name="zt-port-records", site_id=site.id, role="access")
    db.add(node)
    await db.flush()
    db.add(NodeComponent(node_id=node.id, kind="interface", key=PORT, name=PORT, snmp_index="901"))
    item = CatalogItem(
        node_id=node.id, category="interfaces", metric_key="if.oper_status", instance=PORT,
        oid="1.3.6.1.2.1.2.2.1.8.901", value_type="enum", suggested_interval_s=60,
    )  # fmt: skip
    db.add(item)
    await db.flush()
    mon = MonitoredItem(catalog_item_id=item.id, interval_s=60, origin="manual")
    db.add(mon)
    await db.flush()
    return node, item, mon


async def _sample(db: AsyncSession, mon: MonitoredItem, at: datetime, value: str) -> None:
    # the poller keys the series by the CATALOG item, not by the monitored one (runner: item_id)
    await series.write_status(db, at, [(mon.catalog_item_id, value)])
    mon.last_at, mon.last_text = at, value
    await db.flush()


async def _trap(
    db: AsyncSession, node: Node, oid: str, varbinds: list[dict[str, str]], later_s: int = 0
) -> None:
    await service.log_event(
        db, "trap", "synthetic", node_id=node.id,
        payload={"trap_oid": oid, "varbinds": varbinds},
        at=datetime.now(UTC) + timedelta(seconds=later_s),
    )  # fmt: skip
    await db.flush()


async def _fact(db: AsyncSession, node: Node) -> co.PortFact:
    now = datetime.now(UTC)
    return await gather._port_fact(
        db, node, (PORT,), now - timedelta(minutes=15), now + timedelta(minutes=1)
    )


def _if_index(value: str) -> list[dict[str, str]]:
    return [{"name": "ifIndex", "oid": f"1.3.6.1.2.1.2.2.1.1.{value}", "value": value}]


async def test_f01_a_link_up_known_only_by_if_index_ends_the_fall(db: AsyncSession) -> None:
    node, _item, mon = await _port(db)
    await _sample(db, mon, datetime.now(UTC) - timedelta(minutes=5), "down")
    assert (await _fact(db, node)).down
    await _trap(db, node, gather.LINK_UP, _if_index("5555"))  # nobody's index: cannot be ruled out
    assert not (await _fact(db, node)).down
    await _sample(db, mon, datetime.now(UTC), "down")
    assert (await _fact(db, node)).down
    # a sample and a trap less than a second apart would not tell which came first
    await _trap(db, node, gather.LINK_UP, _if_index("901"), later_s=3)
    fact = await _fact(db, node)
    assert not fact.down
    assert any("se recuperó" in why for why in fact.not_down)
    assert any("por su ifIndex 901" in o.text for o in fact.up)


async def test_f09_the_newest_sample_decides_even_if_it_is_neither(db: AsyncSession) -> None:
    node, _item, mon = await _port(db)
    await _sample(db, mon, datetime.now(UTC) - timedelta(minutes=5), "down")
    await _sample(db, mon, datetime.now(UTC) - timedelta(minutes=1), "notPresent")
    fact = await _fact(db, node)
    assert not fact.down
    assert "notPresent" in fact.other[0].text


async def test_alarms_follow_their_episode_and_only_state_alarms_count(db: AsyncSession) -> None:
    node, item, mon = await _port(db)
    errors = CatalogItem(
        node_id=node.id, category="interfaces", metric_key="if.in_errors", instance=PORT,
        oid="1.3.6.1.2.1.2.2.1.14.901", value_type="counter32", suggested_interval_s=60,
    )  # fmt: skip
    db.add(errors)
    await db.flush()
    now = datetime.now(UTC)
    for minutes, value in ((9, "down"), (7, "up"), (5, "down")):
        await _sample(db, mon, now - timedelta(minutes=minutes), value)
    for n, (about, minutes) in enumerate(((item, 8), (item, 4), (errors, 4))):
        db.add(
            Alert(
                node_id=node.id, item_id=about.id, title=f"alarm {n}", severity="warning",
                state="resolved", dedup_key=f"zt-port:{n}", source="rule", opened_at=now - timedelta(minutes=minutes),
            )
        )  # fmt: skip
    await db.flush()
    fact = await _fact(db, node)
    segment = co.Segment("near", "far", (PORT,), (), ("far",))
    same, earlier, other = await gather._other_alarms(
        db, {"near": node}, segment, fact, now - timedelta(minutes=15), now
    )
    assert [("alarm 1" in o.text) for o in same] == [True]
    assert [("alarm 0" in o.text) for o in earlier] == [True]
    assert [("alarm 2" in o.text) for o in other] == [True]
    assert same[0].incident == fact.down[0].incident != earlier[0].incident


async def test_a104_01_an_interface_disabled_at_discovery_proves_no_failure(
    db: AsyncSession,
) -> None:
    node, _item, mon = await _port(db)
    await _sample(db, mon, datetime.now(UTC), "down")
    component = (
        await db.execute(select(NodeComponent).where(NodeComponent.node_id == node.id))
    ).scalar_one()
    component.attrs = {"admin": 2}  # how the standard profile keeps ifAdminStatus
    await db.flush()
    fact = await _fact(db, node)
    assert not fact.down
    assert any("administrativamente" in why for why in fact.not_down)


async def test_a6_01_the_series_is_read_by_the_catalog_item_when_both_ids_differ(
    db: AsyncSession,
) -> None:
    """The state history is stored under catalog_item.id; reading it with monitored_item.id would
    return another item's series (or nothing) as soon as the two sequences are not equal."""
    node, item, mon = await _port(db)
    for _ in range(5):  # make the two ids differ whatever the sequences were
        if item.id != mon.id:
            break
        db.add(MonitoredItem(catalog_item_id=item.id, interval_s=300, origin="manual"))
        await db.flush()
        mon = MonitoredItem(catalog_item_id=item.id, interval_s=60, origin="manual")
        db.add(mon)
        await db.flush()
    assert item.id != mon.id
    # only the stored history (no «last value» on the monitored item to fall back on)
    await series.write_status(db, datetime.now(UTC) - timedelta(minutes=5), [(item.id, "down")])
    await db.flush()
    assert (await _fact(db, node)).down  # found through the catalog item
