"""M10 / 10.1: the profiles discover what a device exposes beyond the basics.

The lab recordings are NOT touched: a synthetic device (written here, in memory) carries the new
tables, and a device without them proves a missing table costs one probe and no error.
"""

from pathlib import Path

import pytest

from ztnms.core.policy import Category
from ztnms.modules.discovery.engine import Budget, discover
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog
from ztnms.modules.discovery.recording import RecordingAgent
from ztnms.modules.discovery.spec import load_base

ROOT = Path(__file__).resolve().parents[2]
CAT = load_catalog(default_profiles_dir())


def budget() -> Budget:
    """A fresh budget per run: its clock starts when it is created (not at import time)."""
    return Budget(max_pdus=100_000, max_seconds=60, max_repetitions=25)


ALL = {c.value for c in Category}

STANDARD = {
    "ospf_area", "ldp_entity", "ldp_peer", "lsr_in_segment", "lsr_out_segment", "lsr_xc",
    "l3vpn_vrf_rt", "bfd_session",
}  # fmt: skip
EXPECTED = {
    "huawei-vrp": {"hw_fan", "hw_power", "hw_alarm_active", "hw_bgp_peer_af", "hw_pw_vc"},
    "cisco-iosxe": {"cisco_cbgp_peer2", "cisco_entity_alarm", "cisco_envmon_fan",
                    "cisco_envmon_supply", "cisco_pw_vc"},
    "cisco-ios": {"cisco_cbgp_peer2", "cisco_entity_alarm", "cisco_envmon_fan",
                  "cisco_envmon_supply", "cisco_pw_vc"},
    "cisco-iosxr": {"cisco_cbgp_peer2", "cisco_entity_alarm"},
}  # fmt: skip


def table_ids(profile_id: str) -> set[str]:
    return {t.id for t in CAT.get(profile_id).discover}


def test_the_new_tables_are_declared_where_they_belong() -> None:
    base = {t.id for t in load_base(CAT.source)}
    assert base >= STANDARD  # IETF tables are read from every vendor's device
    for profile_id, ids in EXPECTED.items():
        assert ids <= table_ids(profile_id), profile_id
    parts = {t.id: t.part.value for t in load_base(CAT.source)}
    assert parts["ospf_area"] == "protocols"
    assert {parts[i] for i in ("lsr_xc", "ldp_entity", "bfd_session", "l3vpn_vrf_rt")} == {"mpls"}
    hw = {t.id: t.part.value for t in CAT.get("huawei-vrp").discover}
    assert (hw["hw_fan"], hw["hw_power"], hw["hw_alarm_active"]) == (
        "environment", "environment", "alarms",
    )  # fmt: skip
    # the inventory columns of ENTITY-MIB (chassis, boards, SFPs, firmware) are kept
    entity = next(t for t in load_base(CAT.source) if t.id == "entity")
    assert {"hw_rev", "fw_rev", "sw_rev", "mfg", "serial", "model"} <= set(entity.columns)


def test_new_categories_exist_in_the_policy() -> None:
    assert Category.ENVIRONMENT.value == "environment"
    assert Category.ALARMS.value == "alarms"
    from ztnms.core import policy as pol

    assert pol.CATEGORY_LABELS[Category.PROTOCOLS].startswith("Routing")
    settings = pol.PolicySettings(discover_environment=False, interval_alarms_s=60)
    assert settings.explicit() == {"discover_environment": False, "interval_alarms_s": 60}
    assert pol.BUILTIN["discover_alarms"] is True


@pytest.mark.parametrize("profile_id", sorted(EXPECTED))
async def test_a_device_without_the_tables_costs_one_probe_each_and_no_error(
    profile_id: str,
) -> None:
    """Existing recordings lack these tables: the probe finds nothing and moves on."""
    recording = ROOT / "lab/recordings/synthetic/generic-linux.snmprec"
    new = [t for t in CAT.get(profile_id).discover if t.id in EXPECTED[profile_id]]
    new += [t for t in load_base(CAT.source) if t.id in STANDARD]
    agent = RecordingAgent(recording)
    res = await discover(agent, new, enabled_parts=ALL, budget=budget())
    assert res.errors == 0
    assert res.incomplete is None
    assert {res.tables[t.id] for t in new} == {"absent"}  # skipped quietly
    assert not res.items
    assert not res.components
    assert agent.pdus <= 2 * len(new)  # one probe per table (plus the leaving PDU), never a walk


def _snmprec(rows: list[tuple[str, int, object]]) -> str:
    def key(row: tuple[str, int, object]) -> list[int]:
        return [int(p) for p in row[0].split(".")]

    return "\n".join(f"{o}|{t}|{v}" for o, t, v in sorted(rows, key=key)) + "\n"


async def _run(tmp_path: Path, profile_id: str, rows: list[tuple[str, int, object]]):  # type: ignore[no-untyped-def]
    path = tmp_path / "device.snmprec"
    path.write_text(_snmprec(rows))
    tables = load_base(CAT.source) + list(CAT.get(profile_id).discover)
    return await discover(RecordingAgent(path), tables, enabled_parts=ALL, budget=budget())


async def test_standard_tables_are_discovered_from_any_vendor(tmp_path: Path) -> None:
    o = "1.3.6.1.2.1"
    rows: list[tuple[str, int, object]] = []
    for area, lsa, spf in (("0.0.0.0", 40, 7), ("0.0.0.1", 12, 3)):  # noqa: S104
        rows += [(f"{o}.14.2.1.7.{area}", 66, lsa), (f"{o}.14.2.1.4.{area}", 65, spf),
                 (f"{o}.14.2.1.5.{area}", 66, 1), (f"{o}.14.2.1.6.{area}", 66, 0)]  # fmt: skip
    rows += [
        (f"{o}.10.166.4.1.2.3.1.4.1.1", 2, 1),
        (f"{o}.10.166.4.1.2.3.1.5.1.1", 2, 2),
    ]  # LDP entity
    rows += [(f"{o}.10.166.4.1.3.2.1.2.1.2.1", 2, 1)]  # LDP peer
    rows += [(f"{o}.10.166.2.1.4.1.2.1", 2, 5), (f"{o}.10.166.2.1.4.1.3.1", 66, 1000)]  # in segment
    rows += [
        (f"{o}.10.166.2.1.7.1.2.1", 2, 5),
        (f"{o}.10.166.2.1.7.1.4.1", 66, 2000),
    ]  # out segment
    rows += [
        (f"{o}.10.166.2.1.10.1.9.1.1.1", 2, 1),
        (f"{o}.10.166.2.1.10.1.10.1.1.1", 2, 1),
    ]  # XC up
    rows += [
        (f"{o}.10.166.2.1.10.1.9.2.1.1", 2, 2),
        (f"{o}.10.166.2.1.10.1.10.2.1.1", 2, 2),
    ]  # XC off
    rows += [(f"{o}.10.166.11.1.2.3.1.5.1.1.1", 4, "RT-A")]
    rows += [(f"{o}.222.1.2.1.9.1", 2, 1), (f"{o}.222.1.2.1.11.1", 2, 4),
             (f"{o}.222.1.2.1.9.2", 2, 2), (f"{o}.222.1.2.1.11.2", 2, 1)]  # fmt: skip
    res = await _run(tmp_path, "generic", rows)
    assert res.errors == 0
    kinds = {c.kind for c in res.components}
    assert {"ospf_area", "ldp_entity", "ldp_peer", "mpls_in_segment", "mpls_out_segment",
            "mpls_xc", "vrf_rt", "bfd_session"} <= kinds  # fmt: skip
    by = {(i.metric_key, i.instance): i for i in res.items}
    lsa = [i for i in res.items if i.metric_key == "ospf.area_lsa_count"]
    assert sorted(i.attrs["value_at_discovery"] for i in lsa) == [12, 40]
    assert any(
        i.metric_key == "ospf.area_spf_runs" and i.value_type == "counter32" for i in res.items
    )
    xc = [i for i in res.items if i.metric_key == "mpls.xc_oper_status"]
    assert sorted(i.recommended for i in xc) == [False, True]  # only the administratively up one
    bfd = [i for i in res.items if i.metric_key == "bfd.session_state"]
    assert sorted(i.recommended for i in bfd) == [False, True]
    assert any(i.metric_key == "mpls.ldp_entity_state" and i.recommended for i in res.items)
    assert all(i.category in ALL for i in res.items)
    assert by  # something was found


async def test_huawei_environment_alarms_and_pseudowires(tmp_path: Path) -> None:
    hw = "1.3.6.1.4.1.2011.5.25"
    rows: list[tuple[str, int, object]] = []
    for slot, present, state, name in ((1, 1, 1, "FAN 1"), (2, 1, 2, "FAN 2"), (3, 2, 1, "FAN 3")):
        e = f"{hw}.31.1.1.10.1"  # hwFanStatusEntry, index slot.sn
        rows += [(f"{e}.6.{slot}.1", 2, present), (f"{e}.7.{slot}.1", 2, state),
                 (f"{e}.8.{slot}.1", 4, f"fan {slot}"), (f"{e}.9.{slot}.1", 4, name)]  # fmt: skip
    p = f"{hw}.31.1.1.18.1"  # hwPwrStatusEntry
    rows += [(f"{p}.5.1.1", 2, 1), (f"{p}.6.1.1", 2, 1), (f"{p}.9.1.1", 4, "PWR 1"),
             (f"{p}.5.2.1", 2, 1), (f"{p}.6.2.1", 2, 2), (f"{p}.9.2.1", 4, "PWR 2")]  # fmt: skip
    a = f"{hw}.180.1.8.1"  # hwAlarmActiveEntry
    rows += [(f"{a}.2.1", 2, 4101), (f"{a}.3.1", 4, "slot 3"), (f"{a}.2.2", 2, 4102),
             (f"{a}.3.2", 4, "port 7")]  # fmt: skip
    v = f"{hw}.119.4.1.1.1.1"  # hwPWVcEntry
    rows += [(f"{v}.1.100.5", 66, 100), (f"{v}.5.100.5", 2, 1), (f"{v}.6.100.5", 66, 16),
             (f"{v}.1.200.5", 66, 200), (f"{v}.5.200.5", 2, 2)]  # fmt: skip
    af = f"{hw}.177.1.1.1.1"  # hwBgpPeerAddrFamilyEntry
    rows += [(f"{af}.2.0.1.1.1.4.10.0.0.1", 2, 1), (f"{af}.3.0.1.1.1.4.10.0.0.1", 2, 1),
             (f"{af}.6.0.1.1.1.4.10.0.0.1", 4, "vpn-a")]  # fmt: skip
    res = await _run(tmp_path, "huawei-vrp", rows)
    assert res.errors == 0
    fans = [i for i in res.items if i.metric_key == "env.hw_fan_state"]
    assert sorted(i.instance for i in fans) == ["FAN 1", "FAN 2"]  # the absent fan is not listed
    assert all(i.category == "environment" and i.recommended for i in fans)
    psu = [i for i in res.items if i.metric_key == "env.hw_psu_state"]
    assert sorted(i.instance for i in psu) == ["PWR 1", "PWR 2"]
    alarms = [c for c in res.components if c.kind == "active_alarm"]
    assert len(alarms) == 2  # the active alarms at discovery time (no readings: they come and go)
    assert not [i for i in res.items if i.category == "alarms"]
    pw = [i for i in res.items if i.metric_key == "mpls.hw_pw_status"]
    assert len(pw) == 2
    assert any(c.kind == "bgp_peer_af" and c.attrs.get("vrf") == "vpn-a" for c in res.components)


async def test_cisco_envmon_cbgp_and_alarms(tmp_path: Path) -> None:
    c = "1.3.6.1.4.1.9"
    rows: list[tuple[str, int, object]] = []
    fan = f"{c}.9.13.1.4.1"
    rows += [
        (f"{fan}.2.1", 4, "Fan 1"),
        (f"{fan}.3.1", 2, 1),
        (f"{fan}.2.2", 4, "Fan 2"),
        (f"{fan}.3.2", 2, 5),
    ]  # Fan 2 is notPresent
    ps = f"{c}.9.13.1.5.1"
    rows += [(f"{ps}.2.1", 4, "PS 1"), (f"{ps}.3.1", 2, 2)]  # warning
    bgp = f"{c}.9.187.1.2.5.1"  # cbgpPeer2Entry, index type.addr
    rows += [(f"{bgp}.3.1.4.10.0.0.9", 2, 6), (f"{bgp}.4.1.4.10.0.0.9", 2, 2),
             (f"{bgp}.11.1.4.10.0.0.9", 66, 65001), (f"{bgp}.18.1.4.10.0.0.9", 65, 4)]  # fmt: skip
    al = f"{c}.9.138.1.2.5.1"  # ceAlarmEntry, index entPhysicalIndex
    rows += [(f"{al}.2.7", 2, 0), ("1.3.6.1.2.1.47.1.1.1.1.7.7", 4, "Slot 0")]
    pw = f"{c}.10.106.1.2.1"  # cpwVcEntry
    rows += [(f"{pw}.10.1", 66, 55), (f"{pw}.21.1", 4, "pw-core"), (f"{pw}.25.1", 2, 1),
             (f"{pw}.26.1", 2, 1)]  # fmt: skip
    res = await _run(tmp_path, "cisco-iosxe", rows)
    assert res.errors == 0
    fans = [i for i in res.items if i.metric_key == "env.fan_state"]
    assert [i.instance for i in fans] == ["Fan 1"]  # notPresent filtered out
    assert [i.metric_key for i in res.items if i.metric_key == "env.psu_state"] == ["env.psu_state"]
    peer = [i for i in res.items if i.metric_key == "bgp.peer2_state"]
    assert len(peer) == 1
    assert peer[0].recommended  # admin = running(2)
    assert any(
        i.metric_key == "bgp.peer2_transitions" and i.value_type == "counter32" for i in res.items
    )
    sev = [i for i in res.items if i.metric_key == "alarm.entity_severity"]
    assert sev
    assert sev[0].category == "alarms"
    assert any(i.metric_key == "mpls.cpw_oper_status" and i.recommended for i in res.items)
