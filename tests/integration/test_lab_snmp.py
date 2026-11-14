"""The simulated lab (``make lab-up``): v2c nodes (snmpsim) and the SNMPv3 node (net-snmp)."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from pysnmp.hlapi.v3arch.asyncio import (
    CommunityData,
    ContextData,
    ObjectIdentity,
    ObjectType,
    SnmpEngine,
    UdpTransportTarget,
    UsmUserData,
    bulk_walk_cmd,
    get_cmd,
    usmAesBlumenthalCfb192Protocol,
    usmAesBlumenthalCfb256Protocol,
    usmAesCfb128Protocol,
    usmAesCfb192Protocol,
    usmAesCfb256Protocol,
    usmHMAC192SHA256AuthProtocol,
    usmHMAC256SHA384AuthProtocol,
    usmHMAC384SHA512AuthProtocol,
    usmHMACSHAAuthProtocol,
)

LAB = Path(__file__).parents[2] / "lab"
SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
IF_HC_IN_OCTETS_ETH0 = "1.3.6.1.2.1.31.1.1.1.6.2"
V3_NODE = "172.31.10.21"

# Expected sysObjectID per lab node IP (communities are shared per vendor family).
EXPECTED_OID = {
    "172.31.10.11": "1.3.6.1.4.1.2011.2.360.1.9",
    "172.31.10.17": "1.3.6.1.4.1.2011.2.62.30",
    "172.31.10.18": "1.3.6.1.4.1.2011.2.297.14",
    "172.31.10.19": "1.3.6.1.4.1.2011.2.23.291",
    "172.31.10.20": "1.3.6.1.4.1.2011.2.239.1",
    "172.31.10.22": "1.3.6.1.4.1.2011.2.999.1",  # synthetic (gen_huawei_atn_sim.py)
    "172.31.10.12": "1.3.6.1.4.1.9.1.2102",
    "172.31.10.14": "1.3.6.1.4.1.8886.23.191",
    "172.31.10.15": "1.3.6.1.4.1.193.218.1.17",
    "172.31.10.16": "1.3.6.1.4.1.193.81.1.1.3",
    "172.31.10.23": "1.3.6.1.4.1.193.81.1.1.3",  # FICTITIOUS (gen_ericsson_minilink_ficticio.py)
    "172.31.10.13": "1.3.6.1.4.1.8072.3.2.10",
}


def lab_nodes() -> list[tuple[str, str]]:
    nodes = []
    for line in (LAB / "snmpsim" / "nodes.conf").read_text().splitlines():
        parts = line.split()
        if parts and not parts[0].startswith("#"):
            nodes.append((parts[0], parts[1]))
    return nodes


@pytest.fixture
async def engine() -> AsyncIterator[SnmpEngine]:
    eng = SnmpEngine()
    yield eng
    eng.close_dispatcher()


async def raw_get(
    engine: SnmpEngine, ip: str, auth: Any, *oids: str, context: str = "", wait: float = 2
) -> tuple[str | None, dict[str, object]]:
    """Return (error, values). error is None on success."""
    target = await UdpTransportTarget.create((ip, 161), timeout=wait, retries=1)
    err_ind, err_status, _, var_binds = await get_cmd(
        engine,
        auth,
        target,
        ContextData(contextName=context),
        *(ObjectType(ObjectIdentity(oid)) for oid in oids),
    )
    if err_ind:
        return str(err_ind), {}
    if err_status:
        return err_status.prettyPrint(), {}
    return None, {str(name): value for name, value in var_binds}


async def v2c_get(engine: SnmpEngine, ip: str, community: str, *oids: str) -> dict[str, object]:
    err, values = await raw_get(engine, ip, CommunityData(community, mpModel=1), *oids)
    if err:
        pytest.fail(f"{ip} ({community}): {err}. Is the lab up? Run `make lab-up`.")
    return values


# --- v2c nodes (snmpsim, one engine per node) --------------------------------------------------


def test_lab_inventory() -> None:
    assert {ip for ip, _ in lab_nodes()} == set(EXPECTED_OID)
    assert (
        sum(c.startswith("zt-huawei") for _, c in lab_nodes()) >= 5
    )  # Huawei is the priority vendor


@pytest.mark.parametrize(("ip", "community"), lab_nodes())
async def test_node_identity(engine: SnmpEngine, ip: str, community: str) -> None:
    values = await v2c_get(engine, ip, community, SYS_OBJECT_ID, SYS_DESCR)
    assert str(values[SYS_OBJECT_ID]) == EXPECTED_OID[ip]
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
        ObjectType(ObjectIdentity("1.3.6.1.2.1")),
        lexicographicMode=False,
        maxRows=60,
    ):
        assert not err_ind, err_ind
        assert not err_status, err_status
        count += len(var_binds)
    assert count > 0


async def test_each_ip_answers_only_its_own_community(engine: SnmpEngine) -> None:
    ip_a, community_a = lab_nodes()[0]
    community_b = next(c for _, c in lab_nodes() if c != community_a)  # another vendor family
    err, _ = await raw_get(
        engine, ip_a, CommunityData(community_b, mpModel=1), SYS_OBJECT_ID, wait=0.5
    )
    assert err is not None  # timeout: strict per-IP isolation (one snmpsim engine per node)


async def test_generic_counters_advance(engine: SnmpEngine) -> None:
    ip = next(ip for ip, c in lab_nodes() if c == "zt-generic")
    first = int(
        (await v2c_get(engine, ip, "zt-generic", IF_HC_IN_OCTETS_ETH0))[IF_HC_IN_OCTETS_ETH0]
    )  # type: ignore[call-overload]
    await asyncio.sleep(1.1)
    second = int(
        (await v2c_get(engine, ip, "zt-generic", IF_HC_IN_OCTETS_ETH0))[IF_HC_IN_OCTETS_ETH0]
    )  # type: ignore[call-overload]
    assert second > first


# --- SNMPv3 node (net-snmp snmpd proxying the Raisecom ROS recording) -------------------------

V3_OK = [
    ("ztv3-noauth", None, None, None, None),
    ("ztv3-sha", usmHMACSHAAuthProtocol, "zt-lab-auth-sha1", None, None),
    (
        "ztv3-sha256-aes128",
        usmHMAC192SHA256AuthProtocol,
        "zt-lab-auth-256",
        usmAesCfb128Protocol,
        "zt-lab-priv-128",
    ),
    (
        "ztv3-sha384-aes192",
        usmHMAC256SHA384AuthProtocol,
        "zt-lab-auth-384",
        usmAesBlumenthalCfb192Protocol,
        "zt-lab-priv-192",
    ),
    (
        "ztv3-sha512-aes256",
        usmHMAC384SHA512AuthProtocol,
        "zt-lab-auth-512",
        usmAesBlumenthalCfb256Protocol,
        "zt-lab-priv-256",
    ),
    (
        "ztv3-sha-aes256",
        usmHMACSHAAuthProtocol,
        "zt-lab-auth-sha256b",
        usmAesBlumenthalCfb256Protocol,
        "zt-lab-priv-sha256b",
    ),
]


def usm(user: str, auth: Any, auth_key: str | None, priv: Any, priv_key: str | None) -> UsmUserData:
    kwargs: dict[str, Any] = {}
    if auth is not None:
        kwargs["authProtocol"] = auth
    if priv is not None:
        kwargs["privProtocol"] = priv
    return UsmUserData(user, auth_key, priv_key, **kwargs)


@pytest.mark.parametrize("user", V3_OK, ids=[u[0] for u in V3_OK])
async def test_v3_node_answers_every_level_and_protocol(
    engine: SnmpEngine, user: tuple[Any, ...]
) -> None:
    err, values = await raw_get(engine, V3_NODE, usm(*user), SYS_OBJECT_ID)
    assert err is None, err
    assert str(values[SYS_OBJECT_ID]) == EXPECTED_OID["172.31.10.14"]  # proxied identity


async def test_v3_node_proxies_lldp(engine: SnmpEngine) -> None:
    target = await UdpTransportTarget.create((V3_NODE, 161), timeout=2, retries=1)
    rows = 0
    async for err_ind, _, _, var_binds in bulk_walk_cmd(
        engine,
        usm(*V3_OK[0]),
        target,
        ContextData(),
        0,
        25,
        ObjectType(ObjectIdentity("1.0.8802.1.1.2.1.4")),
        lexicographicMode=False,
    ):
        assert not err_ind
        rows += len(var_binds)
    assert rows > 0


async def test_v3_wrong_key_is_an_authentication_error(engine: SnmpEngine) -> None:
    user = (
        "ztv3-sha512-aes256",
        usmHMAC384SHA512AuthProtocol,
        "wrong-password",
        usmAesBlumenthalCfb256Protocol,
        "zt-lab-priv-256",
    )
    err, _ = await raw_get(engine, V3_NODE, usm(*user), SYS_OBJECT_ID)
    assert err is not None
    assert "digest" in err.lower()  # pysnmp: "Wrong SNMP PDU digest" (usmStatsWrongDigests)


async def test_v3_unknown_user(engine: SnmpEngine) -> None:
    err, _ = await raw_get(
        engine, V3_NODE, usm("nobody-here", None, None, None, None), SYS_OBJECT_ID
    )
    assert err is not None
    assert "unknown" in err.lower() or "Unknown" in err


async def test_v3_node_refuses_v2c(engine: SnmpEngine) -> None:
    err, _ = await raw_get(
        engine, V3_NODE, CommunityData("zt-raisecom", mpModel=1), SYS_OBJECT_ID, wait=0.5
    )
    assert err is not None


# --- AES-192/256 variants: Blumenthal (net-snmp) vs Reeder "-C" (snmpsim, explicit context) ----


async def test_aes256_variants_differ_with_sha1(engine: SnmpEngine) -> None:
    blumenthal = (
        "ztv3-sha-aes256",
        usmHMACSHAAuthProtocol,
        "zt-lab-auth-sha256b",
        usmAesBlumenthalCfb256Protocol,
        "zt-lab-priv-sha256b",
    )
    reeder_on_blumenthal = (*blumenthal[:3], usmAesCfb256Protocol, blumenthal[4])
    ok, _ = await raw_get(engine, V3_NODE, usm(*blumenthal), SYS_OBJECT_ID)
    bad, _ = await raw_get(engine, V3_NODE, usm(*reeder_on_blumenthal), SYS_OBJECT_ID, wait=1)
    assert ok is None
    assert bad is not None

    reeder = (
        "ztv3-sha-aes256c",
        usmHMACSHAAuthProtocol,
        "zt-lab-auth-r256",
        usmAesCfb256Protocol,
        "zt-lab-priv-r256",
    )
    blumenthal_on_reeder = (*reeder[:3], usmAesBlumenthalCfb256Protocol, reeder[4])
    ok, _ = await raw_get(engine, "172.31.10.13", usm(*reeder), SYS_OBJECT_ID, context="zt-generic")
    bad, _ = await raw_get(
        engine,
        "172.31.10.13",
        usm(*blumenthal_on_reeder),
        SYS_OBJECT_ID,
        context="zt-generic",
        wait=1,
    )
    assert ok is None, ok
    assert bad is not None


async def test_aes192_reeder_node(engine: SnmpEngine) -> None:
    reeder = (
        "ztv3-sha-aes192c",
        usmHMACSHAAuthProtocol,
        "zt-lab-auth-r192",
        usmAesCfb192Protocol,
        "zt-lab-priv-r192",
    )
    err, values = await raw_get(
        engine, "172.31.10.16", usm(*reeder), SYS_OBJECT_ID, context="zt-ericsson"
    )
    assert err is None, err
    assert str(values[SYS_OBJECT_ID]) == EXPECTED_OID["172.31.10.16"]


async def test_synthetic_optical_overlays_are_served(engine: SnmpEngine) -> None:
    """L3: made-up DOM values on the NE8000 (one weak Rx) and entity sensors on the ASR920."""
    hw = "1.3.6.1.4.1.2011.5.25.31.1.1.3.1"
    values = await v2c_get(
        engine, "172.31.10.11", "zt-huawei", f"{hw}.8.17305864", f"{hw}.9.17305864"
    )
    assert int(values[f"{hw}.8.17305864"]) == -2550  # -25.5 dBm: the weak link
    assert int(values[f"{hw}.9.17305864"]) == -500
    sens = "1.3.6.1.4.1.9.9.91.1.1.1.1"
    cisco = await v2c_get(
        engine, "172.31.10.12", "zt-cisco", f"{sens}.1.900004", f"{sens}.4.900004"
    )
    assert int(cisco[f"{sens}.1.900004"]) == 14  # dBm sensor
    assert int(cisco[f"{sens}.4.900004"]) == -254


async def test_synthetic_cpu_memory_and_uptime_overlays(engine: SnmpEngine) -> None:
    """The ASR920 and Linux lab nodes expose CPU, memory and uptime (their recordings had none)."""
    cpu = "1.3.6.1.4.1.9.9.109.1.1.1.1.8.1"
    pool_used = "1.3.6.1.4.1.9.9.221.1.1.1.1.18.1.1"
    pool_free = "1.3.6.1.4.1.9.9.221.1.1.1.1.20.1.1"
    cisco = await v2c_get(
        engine, "172.31.10.12", "zt-cisco", cpu, pool_used, pool_free, "1.3.6.1.2.1.1.3.0"
    )
    assert int(cisco[cpu]) == 23
    assert int(cisco[pool_used]) * 100 // (int(cisco[pool_used]) + int(cisco[pool_free])) == 75
    assert int(cisco["1.3.6.1.2.1.1.3.0"]) > 3_600_000  # sysUpTime: hours of uptime, advancing
    load = "1.3.6.1.2.1.25.3.3.1.2.196608"
    size, used = "1.3.6.1.2.1.25.2.3.1.5.1", "1.3.6.1.2.1.25.2.3.1.6.1"
    linux = await v2c_get(engine, "172.31.10.13", "zt-generic", load, size, used)
    assert int(linux[load]) == 12
    assert int(linux[used]) * 100 // int(linux[size]) == 45


async def test_synthetic_temperature_overlays_are_served(engine: SnmpEngine) -> None:
    envmon = "1.3.6.1.4.1.9.9.13.1.3.1"
    cisco = await v2c_get(
        engine, "172.31.10.12", "zt-cisco", f"{envmon}.2.1", f"{envmon}.3.1", f"{envmon}.3.2"
    )
    assert str(cisco[f"{envmon}.2.1"]) == "CPU temperature"
    assert (int(cisco[f"{envmon}.3.1"]), int(cisco[f"{envmon}.3.2"])) == (42, 35)
    lm = "1.3.6.1.4.1.2021.13.16.2.1"
    linux = await v2c_get(engine, "172.31.10.13", "zt-generic", f"{lm}.2.1", f"{lm}.3.1")
    assert str(linux[f"{lm}.2.1"]) == "CPU"
    assert int(linux[f"{lm}.3.1"]) == 48000  # milli-degrees


async def test_temperature_is_discovered_and_recommended_on_the_lab_nodes() -> None:
    """The profiles read the new tables: the synthetic temperatures show up as recommended items
    (offline: the overlay is merged over the recording, then the real discovery engine runs)."""
    import importlib.util
    import shutil
    import tempfile

    from ztnms.modules.discovery.engine import Budget, discover
    from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog
    from ztnms.modules.discovery.recording import RecordingAgent
    from ztnms.modules.discovery.spec import load_base

    root = LAB / "recordings"
    spec = importlib.util.spec_from_file_location(
        "merge_overlay", LAB / "snmpsim" / "merge_overlay.py"
    )
    assert spec is not None
    assert spec.loader is not None
    merge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(merge)
    catalog = load_catalog(default_profiles_dir())
    cases = (
        (
            "172.31.10.12",
            "librenms/iosxe_asr920.snmprec",
            "cisco-iosxe",
            {"CPU temperature": 42.0, "Intake temperature": 35.0},
        ),
        ("172.31.10.13", "synthetic/generic-linux.snmprec", "net-snmp-linux", {"CPU": 48.0}),
    )
    for ip, rec, profile_id, expected in cases:
        with tempfile.TemporaryDirectory() as tmp:
            merged = Path(tmp) / "node.snmprec"
            shutil.copy(root / rec, merged)
            merge.main(merged, root / "overlays" / f"{ip}.snmprec")
            tables = load_base(catalog.source) + list(catalog.get(profile_id).discover)
            res = await discover(
                RecordingAgent(merged),
                tables,
                enabled_parts={"base"},
                budget=Budget(max_pdus=100_000, max_seconds=60, max_repetitions=25),
            )
        temps = {
            i.instance: (i.attrs.get("value_at_discovery"), i.recommended)
            for i in res.items
            if i.metric_key == "sensor.temperature"
        }
        assert {k: v[0] for k, v in temps.items()} == expected, ip
        assert all(v[1] for v in temps.values()), ip  # recommended: on by default
