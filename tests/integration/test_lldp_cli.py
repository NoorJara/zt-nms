"""M5/E2: LLDP learned by CLI from zt-lab-cli (SSH and Telnet): storage, matching with known nodes,
coherence of both ends, stale handling and the pipeline stage. LLDP never comes from SNMP."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration import cli_lab
from ztnms.core import pipeline
from ztnms.core.config import Settings
from ztnms.core.db import create_session_factory
from ztnms.core.models import LldpNeighbor, Node
from ztnms.core.modules import StageStatus, load_modules
from ztnms.modules.cli import service
from ztnms.modules.cli.parsers.lldp import LldpRecord, canon_if
from ztnms.modules.topology import lldp
from ztnms.modules.topology.stage import lldp_stage

STAGES = load_modules(["snmp", "discovery", "cli", "topology"]).pipeline_stages


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)
    async with f() as db:
        await cli_lab.clean(db)
    service.reset_limits()
    yield f
    async with f() as db:
        await cli_lab.clean(db)


async def _rows(fac: async_sessionmaker[AsyncSession], node_id: int) -> list[LldpNeighbor]:
    async with fac() as db:
        res = await db.execute(
            select(LldpNeighbor)
            .where(LldpNeighbor.node_id == node_id)
            .order_by(LldpNeighbor.local_if)
        )
        return list(res.scalars())


@pytest.mark.parametrize("method", ["ssh", "telnet"])
async def test_lab_lldp_is_discovered_by_cli_and_both_ends_agree(
    method: str, fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings, method=method)
    for node_id in ids.values():
        await lldp.collect_node(fac, settings, node_id)

    atn = await _rows(fac, ids["zt-atn-sim"])
    assert [(r.local_if, r.remote_sys_name) for r in atn] == [
        ("GigabitEthernet0/0/1", "zt-xr-sim"),
        ("GigabitEthernet0/0/2", "zt-xe-sim"),
        ("GigabitEthernet0/0/3", "zt-ext-sim"),
    ]
    # known neighbours are linked to their node; the unknown one is not (a suggestion for later)
    assert [r.remote_node_id for r in atn] == [ids["zt-xr-sim"], ids["zt-xe-sim"], None]

    # coherence: if A sees B on (a, b), B sees A on (b, a)
    everything = {n: await _rows(fac, i) for n, i in ids.items()}
    by_id = {i: n for n, i in ids.items()}
    checked = 0
    for name, rows in everything.items():
        for r in rows:
            if r.remote_node_id is None:
                continue
            back = [
                x
                for x in everything[by_id[r.remote_node_id]]
                if x.remote_node_id == ids[name]
                and canon_if(x.local_if) == canon_if(r.remote_if)
                and canon_if(x.remote_if) == canon_if(r.local_if)
            ]
            assert len(back) == 1, f"{name} {r.local_if} -> {r.remote_sys_name}: no reverse entry"
            checked += 1
    assert checked == 6  # three P2P links, both directions


async def test_refresh_does_not_duplicate_and_missing_neighbours_go_stale(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings)
    node_id = ids["zt-atn-sim"]
    await lldp.collect_node(fac, settings, node_id)
    summary = await lldp.collect_node(fac, settings, node_id)
    assert summary.new == 0
    assert len(await _rows(fac, node_id)) == 3
    # the device stops reporting two neighbours: stale only after two collections, never deleted
    only = [
        LldpRecord(
            "GigabitEthernet0/0/1", "00:e0:fc:10:01:02", "GigabitEthernet0/0/0/1",
            None, "zt-xr-sim", "172.31.10.102", 100,
        )
    ]  # fmt: skip
    async with fac() as db:
        node = await db.get(Node, node_id)
        assert node is not None
        first = await lldp.store(db, node, only)
        assert first.gone == 0
        second = await lldp.store(db, node, only)
        assert second.gone == 2
        await db.commit()
    rows = await _rows(fac, node_id)
    assert [(r.local_if[-1], r.state) for r in rows] == [
        ("1", "active"),
        ("2", "stale"),
        ("3", "stale"),
    ]


async def test_a_node_added_later_is_linked_and_chassis_is_learned(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings)
    async with fac() as db:  # the XR node does not exist yet in zt-nms for this first collection
        xr = await db.get(Node, ids["zt-xr-sim"])
        assert xr is not None
        xr.sys_name, xr.mgmt_ip = "other", "172.31.10.150"
        await db.commit()
    await lldp.collect_node(fac, settings, ids["zt-atn-sim"])
    assert (await _rows(fac, ids["zt-atn-sim"]))[0].remote_node_id is None
    async with fac() as db:
        xr = await db.get(Node, ids["zt-xr-sim"])
        assert xr is not None
        xr.sys_name, xr.mgmt_ip = "zt-xr-sim", "172.31.10.102"
        assert await lldp.rematch_unlinked(db) >= 1
        await db.commit()
        assert "00:e0:fc:10:01:02" in (xr.attrs or {})["lldp_chassis"]
    # now the chassis id alone identifies it, even if the far end reports another name and IP
    async with fac() as db:
        node = await db.get(Node, ids["zt-atn-sim"])
        assert node is not None
        rec = LldpRecord("Gi9", "00:e0:fc:10:01:02", "x", None, "renamed", "10.9.9.9", None)
        assert await lldp.match_remote(db, node, rec) == ids["zt-xr-sim"]


async def test_stage_skips_nodes_without_cli_and_profiles_without_lldp(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings)
    async with fac() as db:
        a = await db.get(Node, ids["zt-atn-sim"])
        b = await db.get(Node, ids["zt-xr-sim"])
        assert a is not None
        assert b is not None
        a.cli_method, a.cli_credential_id = "none", None
        b.profile_id = "ericsson-ipos"  # no CLI block: no parser until a real sample exists
        await db.commit()
    for name in ("zt-atn-sim", "zt-xr-sim"):
        async with fac() as db:
            await pipeline.enqueue(db, ids[name], STAGES, only=["lldp"])
            await db.commit()
    from ztnms.core.modules import StageContext

    class _Policy:
        pass

    for name in ("zt-atn-sim", "zt-xr-sim"):
        out = await lldp_stage(StageContext(ids[name], fac, settings, _Policy()))
        assert out.status is StageStatus.SKIPPED, out.reason
