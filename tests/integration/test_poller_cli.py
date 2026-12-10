# ruff: noqa: E501
"""Piece C2: the poller's CLI lane (fake CLI, real database). Synthetic node 198.18.247.x."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import cli_items
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_session_factory
from ztnms.core.models import MonitoredItem, Node, PollerCycle, Site
from ztnms.modules.cli import service as cli_service
from ztnms.modules.poller import runner
from ztnms.modules.poller.worker import Poller

SITE = "tp-cli"
OUT = "TOTAL: 7 Session(s) Found.\n"


def _fake_cli(monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    """Replace the two halves of a CLI run (database: prepare, network: execute) with a fake whose
    results come from ``answer(keys)``; the lane under test is the poller's, not the device's."""

    async def prepare(db: Any, st: Any, nd: Any, spec: Any, keys: Any, **kw: Any) -> Any:
        return SimpleNamespace(
            keys=list(keys), node_id=nd.id, hostkeys=SimpleNamespace(events=[]),
            stamp={}, started=datetime.now(UTC),
        )  # fmt: skip

    async def execute(prep: Any, st: Any) -> tuple[list[Any], Any]:
        return await answer(prep.keys), None

    monkeypatch.setattr(cli_service, "prepare", prepare)
    monkeypatch.setattr(cli_service, "execute", execute)


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            await db.execute(
                text(
                    "DELETE FROM sample WHERE item_id IN (SELECT id FROM catalog_item WHERE node_id IN "
                    "(SELECT id FROM node WHERE site_id IN (SELECT id FROM site WHERE name = :s)))"
                ),
                {"s": SITE},
            )
            sites = select(Site.id).where(Site.name == SITE)
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name == SITE))
            await db.execute(delete(PollerCycle))
            await db.commit()

    await clean()
    yield f
    await clean()


async def _node(db: AsyncSession) -> tuple[Node, int]:
    site = await inv.save_site(db, site=None, name=SITE)
    node = await inv.create_node(
        db, mgmt_ip="198.18.247.1", site_id=site.id, role=inv.NodeRole.PE, snmp_credential_id=None
    )
    node.profile_id = "huawei-vrp"
    spec = cli_items.validate(
        __import__("ztnms.modules.discovery.service", fromlist=["catalog"]).catalog().get("huawei-vrp").cli,
        "LDP total", "mpls_ldp_session", r"TOTAL:\s+(\d+)", "valor", "gauge", "", "300",
    )  # fmt: skip
    item = await cli_items.add_to_node(db, node, spec, user_id=None)
    assert item is not None
    await db.flush()
    return node, int(item.id)


async def _due(fac: async_sessionmaker[AsyncSession], seconds: int) -> None:
    async with fac() as db:
        await db.execute(
            text(
                "UPDATE monitored_item SET poll_slot_at = NULL, last_polled_at = now() - make_interval(secs => :s)"
            ),
            {"s": seconds},
        )
        await db.commit()


async def test_cli_items_are_read_in_their_own_lane(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with fac() as db:
        node, item_id = await _node(db)
        await db.commit()
    asked: list[list[str]] = []

    async def answer(keys: Any) -> list[Any]:
        asked.append(list(keys))  # a poll is not an operator action: it never writes an audit row
        return [cli_service.CommandResult(k, k, True, OUT) for k in keys]

    _fake_cli(monkeypatch, answer)

    async def snmp(job: runner.NodeJob) -> runner.Reading:
        raise AssertionError("an item without OID must never reach the SNMP reader")

    p = Poller(fac, settings, reader=snmp)

    await _due(fac, 100)  # interval 300: not due yet, and 60 s would still be under the CLI minimum
    assert await p.tick() == 0

    await _due(fac, 400)
    assert await p.tick() == 1
    await p.drain()
    assert asked == [["mpls_ldp_session"]]
    async with fac() as db:
        mon = (
            await db.execute(select(MonitoredItem).where(MonitoredItem.catalog_item_id == item_id))
        ).scalar_one()
        assert mon.last_value == 7.0
        assert mon.last_error is None
        got = await db.get(Node, node.id)
        assert got is not None
        assert got.status != "up"  # a CLI read does not say the node answers SNMP


async def test_a_short_interval_is_held_to_the_cli_minimum(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with fac() as db:
        await _node(db)
        await db.execute(text("UPDATE monitored_item SET interval_s = 30"))
        await db.commit()

    async def answer(keys: Any) -> list[Any]:
        return [cli_service.CommandResult("mpls_ldp_session", "c", True, OUT)]

    _fake_cli(monkeypatch, answer)
    p = Poller(fac, settings)
    await _due(fac, 100)
    assert await p.tick() == 0  # 30 s configured, 300 s applied


async def test_failures_are_said_on_the_item(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with fac() as db:
        _node_row, item_id = await _node(db)
        await db.commit()
    calls = {"n": 0}

    async def answer(keys: Any) -> list[Any]:
        calls["n"] += 1
        if calls["n"] == 1:
            return [cli_service.CommandResult("mpls_ldp_session", "c", True, "nothing useful")]
        return [cli_service.CommandResult("mpls_ldp_session", "c", False, error="timeout")]

    _fake_cli(monkeypatch, answer)
    p = Poller(fac, settings)
    for expected in ("no encontró nada", "timeout"):
        await _due(fac, 400)
        await p.tick()
        await p.drain()
        async with fac() as db:
            mon = (
                await db.execute(
                    select(MonitoredItem).where(MonitoredItem.catalog_item_id == item_id)
                )
            ).scalar_one()
            assert expected in (mon.last_error or "")


async def test_the_lane_reads_a_real_session_against_zt_lab_cli(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """No fakes: poller -> prepare + execute -> SSH session of the simulated VRP -> regex -> history."""
    from tests.integration import cli_lab
    from ztnms.modules.discovery.service import catalog

    async with fac() as db:
        await cli_lab.clean(db)
    cli_service.reset_limits()
    try:
        ids = await cli_lab.lab_nodes(fac, settings, method="ssh")
        async with fac() as db:
            node = await db.get(Node, ids["zt-atn-sim"])
            assert node is not None
            node.profile_id = "huawei-vrp"
            spec = cli_items.validate(
                catalog().get("huawei-vrp").cli,  # type: ignore[union-attr]
                "LDP total", "mpls_ldp_session", r"TOTAL:\s+(\d+)", "valor", "gauge", "", "300",
            )  # fmt: skip
            item = await cli_items.add_to_node(db, node, spec, user_id=None)
            assert item is not None
            item_id = int(item.id)
            await db.commit()
        await _due(fac, 400)
        p = Poller(fac, settings)
        assert await p.tick() >= 1
        await p.drain()
        async with fac() as db:
            mon = (
                await db.execute(
                    select(MonitoredItem).where(MonitoredItem.catalog_item_id == item_id)
                )
            ).scalar_one()
            assert mon.last_error is None, mon.last_error
            assert mon.last_value == 2.0  # «TOTAL: 2 Session(s) Found.» in lab/cli-sim
        assert cli_lab.forbidden_log().strip() == ""
    finally:
        async with fac() as db:
            await cli_lab.clean(db)
