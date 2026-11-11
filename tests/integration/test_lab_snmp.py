"""The simulated lab (``make lab-up``) answers SNMP on every node in lab/snmpsim/nodes.conf."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from pysnmp.hlapi.v3arch.asyncio import (
    CommunityData,
    ContextData,
    ObjectIdentity,
    ObjectType,
    SnmpEngine,
    UdpTransportTarget,
    bulk_walk_cmd,
    get_cmd,
)

NODES_CONF = Path(__file__).parents[2] / "lab" / "snmpsim" / "nodes.conf"

SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
IF_HC_IN_OCTETS_ETH0 = "1.3.6.1.2.1.31.1.1.1.6.2"

# Expected enterprise subtree of sysObjectID per lab community (ARCHITECTURE section 4.2).
EXPECTED_ENTERPRISE = {
    "zt-huawei-vrp": "1.3.6.1.4.1.2011.",
    "zt-cisco-iosxe": "1.3.6.1.4.1.9.",
    "zt-generic": "1.3.6.1.4.1.8072.",
}


def lab_nodes() -> list[tuple[str, str]]:
    nodes = []
    for line in NODES_CONF.read_text().splitlines():
        parts = line.split()
        if parts and not parts[0].startswith("#"):
            nodes.append((parts[0], parts[1]))
    return nodes


@pytest.fixture
async def engine() -> AsyncIterator[SnmpEngine]:
    eng = SnmpEngine()
    yield eng
    eng.close_dispatcher()


async def snmp_get(engine: SnmpEngine, ip: str, community: str, *oids: str) -> dict[str, object]:
    target = await UdpTransportTarget.create((ip, 161), timeout=2, retries=1)
    err_ind, err_status, _, var_binds = await get_cmd(
        engine,
        CommunityData(community, mpModel=1),
        target,
        ContextData(),
        *(ObjectType(ObjectIdentity(oid)) for oid in oids),
    )
    if err_ind:
        pytest.fail(f"{ip} ({community}): {err_ind}. Is the lab up? Run `make lab-up`.")
    assert not err_status, f"{ip}: {err_status.prettyPrint()}"
    return {str(name): value for name, value in var_binds}


def test_lab_has_the_three_m0_nodes() -> None:
    assert {c for _, c in lab_nodes()} == set(EXPECTED_ENTERPRISE)
    assert all(ip.startswith("172.31.10.") for ip, _ in lab_nodes())


@pytest.mark.parametrize(("ip", "community"), lab_nodes())
async def test_node_identity(engine: SnmpEngine, ip: str, community: str) -> None:
    values = await snmp_get(engine, ip, community, SYS_OBJECT_ID, SYS_DESCR)
    sys_object_id = str(values[SYS_OBJECT_ID])
    assert sys_object_id.startswith(EXPECTED_ENTERPRISE[community])
    assert str(values[SYS_DESCR])


@pytest.mark.parametrize(("ip", "community"), lab_nodes())
async def test_node_is_walkable(engine: SnmpEngine, ip: str, community: str) -> None:
    target = await UdpTransportTarget.create((ip, 161), timeout=2, retries=1)
    count = 0
    async for err_ind, err_status, _, var_binds in bulk_walk_cmd(
        engine,
        CommunityData(community, mpModel=1),
        target,
        ContextData(),
        0,
        25,
        ObjectType(ObjectIdentity("1.3.6.1.2.1.2")),  # interfaces subtree (ifTable)
        lexicographicMode=False,
    ):
        assert not err_ind, err_ind
        assert not err_status, err_status
        count += len(var_binds)
    assert count > 0


async def test_generic_counters_advance(engine: SnmpEngine) -> None:
    ip = next(ip for ip, c in lab_nodes() if c == "zt-generic")
    first = int(single_value(await snmp_get(engine, ip, "zt-generic", IF_HC_IN_OCTETS_ETH0)))
    await asyncio.sleep(1.1)
    second = int(single_value(await snmp_get(engine, ip, "zt-generic", IF_HC_IN_OCTETS_ETH0)))
    assert second > first


async def test_unknown_community_gets_no_answer(engine: SnmpEngine) -> None:
    ip, _ = lab_nodes()[0]
    target = await UdpTransportTarget.create((ip, 161), timeout=0.5, retries=0)
    err_ind, *_ = await get_cmd(
        engine,
        CommunityData("not-a-lab-community", mpModel=1),
        target,
        ContextData(),
        ObjectType(ObjectIdentity(SYS_OBJECT_ID)),
    )
    assert err_ind  # request timed out


def single_value(values: dict[str, object]) -> object:
    (value,) = values.values()
    return value
