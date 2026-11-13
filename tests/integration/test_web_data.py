# ruff: noqa: E501  (long literal SQL strings in fixtures)
"""M6: the data view and the home panel show what the poller collected (fake SNMP reader, real
database and web)."""

import asyncio
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration.test_poller import (
    CPU,
    IN32,
    IN_OCT,
    OPER,
    RX,
    UPTIME,
    FakeDevice,
    _node,
    _poll,
)
from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import dashboard
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, PollerCycle, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.poller.worker import Poller

MODULES = load_modules(["about", "snmp", "discovery", "poller"])
HOST = "172.31.10.241"


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            sites = select(Site.id).where(Site.name.like("tp-%"))
            await db.execute(
                text(
                    "DELETE FROM sample WHERE item_id IN (SELECT id FROM catalog_item WHERE node_id IN "
                    "(SELECT id FROM node WHERE site_id IN (SELECT id FROM site WHERE name LIKE 'tp-%')))"
                )
            )
            await db.execute(
                text(
                    "DELETE FROM sample_status WHERE item_id IN (SELECT id FROM catalog_item WHERE "
                    "node_id IN (SELECT id FROM node WHERE site_id IN "
                    "(SELECT id FROM site WHERE name LIKE 'tp-%')))"
                )
            )
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name.like("tp-%")))
            await db.execute(delete(PollerCycle))
            await db.commit()

    await clean()
    yield f
    await clean()


async def _collect(fac: async_sessionmaker[AsyncSession], settings: Settings) -> int:
    async with fac() as db:
        node, _ids = await _node(
            db,
            HOST,
            [
                ("cpu.usage", CPU, "gauge", {}),
                ("if.in_octets", IN_OCT, "counter64", {}),
                ("if.in_errors", IN32, "counter32", {}),
                ("if.oper_status", OPER, "enum", {}),
                (
                    "optic.rx_power",
                    RX,
                    "gauge",
                    {"scale": 0.01, "thresholds": {"warn_low": -22.0, "warn_high": 0.0}},
                ),
            ],
        )
        # the interface items share an instance name, like the real catalog does
        await db.execute(
            text(
                "UPDATE catalog_item SET instance = 'GigabitEthernet0/0/1', category = 'interfaces' "
                "WHERE node_id = :n AND metric_key LIKE 'if.%'"
            ),
            {"n": node.id},
        )
        await db.execute(
            text(
                "UPDATE catalog_item SET instance = 'Gi0/0/1 optic', category = 'optics' "
                "WHERE node_id = :n AND metric_key LIKE 'optic.%'"
            ),
            {"n": node.id},
        )
        await db.execute(
            text(
                "UPDATE catalog_item SET category = 'base' WHERE node_id = :n AND metric_key = 'cpu.usage'"
            ),
            {"n": node.id},
        )
        await db.commit()
        node_id = node.id
    dev = FakeDevice()
    p = Poller(fac, settings, reader=dev)
    for step in range(3):
        dev.values[HOST] = {
            UPTIME: 800_000 + step * 100,
            CPU: 20 + step * 5,
            IN_OCT: 1_000_000 + step * 50_000,
            IN32: 10 + step * 4,  # errors growing: a rate above zero
            OPER: 1,
            RX: -2500,  # -25 dBm: below the transceiver's own warning limit (-22)
        }
        await _poll(p, fac)
        await asyncio.sleep(1.05)
    await p.flush_stats()
    return node_id


async def test_dashboard_reports_real_errors_and_degraded_optics(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        before = await dashboard.interface_counts(db)
    await _collect(fac, settings)
    async with fac() as db:
        after = await dashboard.interface_counts(db)
    assert after["with_errors"] is not None
    assert after["with_errors"] >= (before["with_errors"] or 0) + 1
    assert after["degraded_optics"] is not None
    assert after["degraded_optics"] >= (before["degraded_optics"] or 0) + 1


def test_data_pages_show_values_and_charts(settings: Settings) -> None:
    viewer = make_user(settings, UserRole.VIEWER, tag="data")

    async def go() -> int:
        engine = create_engine(settings, pool_size=2)
        try:
            fac = create_session_factory(engine)
            async with fac() as db:
                sites = select(Site.id).where(Site.name.like("tp-%"))
                await db.execute(delete(Node).where(Node.site_id.in_(sites)))
                await db.commit()
            return await _collect(fac, settings)
        finally:
            await engine.dispose()

    node_id = run(go())
    try:
        with client_for(settings, MODULES) as client:
            login(client, viewer)
            page = client.get(f"/inventory/nodes/{node_id}/data")
            assert page.status_code == 200
            assert "<svg" in page.text  # the CPU chart of the base section
            assert "cpu.usage" in page.text
            assert "GigabitEthernet0/0/1" in page.text
            assert "up" in page.text  # the interface state, as a word
            assert "state-ok-text" in page.text  # and coloured as healthy
            for rng in ("1h", "6h", "7d"):
                assert (
                    client.get(
                        f"/inventory/nodes/{node_id}/data", params={"range": rng}
                    ).status_code
                    == 200
                )
            assert (
                client.get(
                    f"/inventory/nodes/{node_id}/data", params={"range": "bogus"}
                ).status_code
                == 200
            )

            inst = client.get(
                f"/inventory/nodes/{node_id}/data/instance",
                params={"category": "interfaces", "instance": "GigabitEthernet0/0/1"},
            )
            assert inst.status_code == 200
            assert inst.text.count('<svg class="chart') >= 3  # traffic, errors, state strip
            assert "entrada" in inst.text  # series legend
            assert (
                client.get(
                    f"/inventory/nodes/{node_id}/data/instance",
                    params={"category": "x", "instance": "y"},
                ).status_code
                == 404
            )
            assert client.get("/inventory/nodes/99999999/data").status_code == 404

            home = client.get("/ui/home/panels")
            assert home.status_code == 200
            assert "Con errores" in home.text
    finally:
        cleanup(settings)

        async def drop() -> None:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    sites = select(Site.id).where(Site.name.like("tp-%"))
                    await db.execute(delete(Node).where(Node.site_id.in_(sites)))
                    await db.execute(delete(Site).where(Site.name.like("tp-%")))
                    await db.execute(delete(PollerCycle))
                    await db.commit()
            finally:
                await engine.dispose()

        run(drop())


def test_empty_node_explains_what_to_do(settings: Settings) -> None:
    viewer = make_user(settings, UserRole.VIEWER, tag="dataempty")

    async def mk() -> int:
        from ztnms.core import inventory as inv

        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                site = await inv.save_site(db, site=None, name="tp-empty")
                node = await inv.create_node(
                    db, mgmt_ip="172.31.10.249", site_id=site.id, role=inv.NodeRole.PE,
                    snmp_credential_id=None,
                )  # fmt: skip
                await db.commit()
                return node.id
        finally:
            await engine.dispose()

    node_id = run(mk())
    try:
        with client_for(settings, MODULES) as client:
            login(client, viewer)
            page = client.get(f"/inventory/nodes/{node_id}/data")
            assert page.status_code == 200
            assert "Todavía no hay nada activado" in page.text
            assert "catálogo" in page.text
    finally:

        async def drop() -> None:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    await db.execute(
                        delete(Node).where(
                            Node.site_id.in_(select(Site.id).where(Site.name == "tp-empty"))
                        )
                    )
                    await db.execute(delete(Site).where(Site.name == "tp-empty"))
                    await db.commit()
            finally:
                await engine.dispose()

        run(drop())
        cleanup(settings)
