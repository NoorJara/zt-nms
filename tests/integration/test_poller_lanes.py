# ruff: noqa: F811
"""Audit #3: the CLI and SNMP lanes are separate. A saturated CLI lane (slow devices) neither takes
places of the SNMP lane nor holds PostgreSQL connections while it waits for the device, and a CLI
job that waits too long for a CLI slot becomes an error of its own. Synthetic nodes 198.18.248.x."""

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.test_poller import CPU, UPTIME, FakeDevice, _due_now, _node, fac  # noqa: F401
from ztnms.core import cli_items
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.models import MonitoredItem, Node, Site
from ztnms.modules.cli import service as cli_service
from ztnms.modules.discovery.service import catalog
from ztnms.modules.poller.worker import Poller


async def _cli_node(db: AsyncSession, ip: str) -> int:
    site = (await db.execute(select(Site).where(Site.name == "tp-poll"))).scalar_one()
    node = await inv.create_node(
        db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.PE, snmp_credential_id=None
    )
    node.profile_id = "huawei-vrp"
    spec = cli_items.validate(
        catalog().get("huawei-vrp").cli,  # type: ignore[union-attr]
        "LDP total", "mpls_ldp_session", r"TOTAL:\s+(\d+)", "valor", "gauge", "", "300",
    )  # fmt: skip
    item = await cli_items.add_to_node(db, node, spec, user_id=None)
    assert item is not None
    await db.flush()
    return int(item.id)


class SlowCli:
    """A CLI that never answers until ``gate`` is set; records what the database pool held."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.gate = asyncio.Event()
        self.started = 0
        self.db_open_during_wait: list[bool] = []
        self._dbs: list[Any] = []

        async def prepare(db: Any, st: Any, nd: Any, spec: Any, keys: Any, **kw: Any) -> Any:
            self._dbs.append(db)
            return SimpleNamespace(
                keys=list(keys), node_id=nd.id, hostkeys=SimpleNamespace(events=[])
            )

        async def execute(prep: Any, st: Any) -> tuple[list[Any], Any]:
            self.started += 1
            # the poller's session of this job must be closed before the device is contacted
            self.db_open_during_wait.append(self._dbs[-1].in_transaction())
            await self.gate.wait()
            out = "TOTAL: 3 Session(s) Found.\n"
            return [cli_service.CommandResult(k, k, True, out) for k in prep.keys], None

        monkeypatch.setattr(cli_service, "prepare", prepare)
        monkeypatch.setattr(cli_service, "execute", execute)


@pytest.fixture
async def lanes(
    fac: async_sessionmaker[AsyncSession],
) -> tuple[async_sessionmaker[AsyncSession], int, list[int]]:
    """One SNMP node (a CPU item) and two CLI nodes."""
    async with fac() as db:
        _snmp, ids = await _node(db, "198.18.248.1", [("cpu.usage", CPU, "gauge", {})])
        cli_items_ids = [await _cli_node(db, f"198.18.248.{i}") for i in (2, 3)]
        await db.commit()
    return fac, ids["cpu.usage"], cli_items_ids


async def _last(fac: async_sessionmaker[AsyncSession], item_id: int) -> MonitoredItem:
    async with fac() as db:
        return (
            await db.execute(select(MonitoredItem).where(MonitoredItem.catalog_item_id == item_id))
        ).scalar_one()


async def _until(cond: Any, seconds: float = 5.0) -> None:
    for _ in range(int(seconds / 0.05)):
        if await cond():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("the condition never held")


async def test_snmp_keeps_collecting_with_the_cli_lane_saturated(
    lanes: tuple[async_sessionmaker[AsyncSession], int, list[int]],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fac, cpu_item, _cli = lanes
    slow = SlowCli(monkeypatch)
    device = FakeDevice()
    device.values["198.18.248.1"] = {UPTIME: 1000, CPU: 42}
    # one CLI slot and ONE place in the whole poller: the old shared semaphore would let a waiting
    # CLI job starve SNMP
    tight = settings.model_copy(update={"poller_cli_sessions": 1, "poller_max_inflight": 1})
    p = Poller(fac, tight, reader=device)
    await _due_now(fac)
    assert await p.tick() == 3  # two CLI nodes (one runs, one waits for the slot) + the SNMP node

    async def sampled() -> bool:
        return (await _last(fac, cpu_item)).last_value == 42.0

    await _until(sampled)  # SNMP collected while the CLI lane was blocked
    assert slow.started == 1  # the second CLI job is queued for a CLI slot, not running
    assert slow.db_open_during_wait == [
        False
    ]  # no database session held while waiting for the device
    slow.gate.set()
    await p.drain()
    assert slow.started == 2


async def test_a_cli_job_that_waits_too_long_is_an_error_of_its_own(
    lanes: tuple[async_sessionmaker[AsyncSession], int, list[int]],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fac, _cpu, cli_ids = lanes
    slow = SlowCli(monkeypatch)
    tight = settings.model_copy(update={"poller_cli_sessions": 1, "poller_cli_wait_s": 0.3})
    p = Poller(fac, tight, reader=FakeDevice())
    async with fac() as db:
        await db.execute(
            text(
                "UPDATE monitored_item SET poll_slot_at = NULL, "
                "last_polled_at = now() - interval '1 hour'"
            )
        )
        await db.commit()
    await p.tick()

    async def waited() -> bool:
        errors = [(await _last(fac, i)).last_error or "" for i in cli_ids]
        return any("cola CLI llena" in e for e in errors)

    await _until(waited)  # the one that did not get the slot says why, on its own item
    slow.gate.set()
    await p.drain()
    node_rows = await _nodes_status(fac)
    assert "up" not in node_rows  # a CLI problem never changes a node's SNMP state


async def _nodes_status(fac: async_sessionmaker[AsyncSession]) -> set[str]:
    async with fac() as db:
        rows = await db.execute(
            select(Node.status).where(text("host(mgmt_ip) IN ('198.18.248.2', '198.18.248.3')"))
        )
        return set(rows.scalars())
