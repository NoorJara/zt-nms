"""M11 (ADR-044) / 11.1: transport profiles read from the lab recordings, offline.

What is checked where:
  * real lab recordings: Ericsson MINI-LINK TN (radio), Raisecom ROS and Ericsson SSR (optics);
  * the FICTITIOUS node (synthetic/ericsson-minilink-ficticio): the ACM/capacity tables,
    whose values are invented: those tests prove the profile reads the tables, not that a real TN
    answers so.
No recording is modified; a device without the tables costs one probe each and no error.
"""

from collections import Counter
from pathlib import Path

import pytest

from ztnms.core import series_enums as se
from ztnms.core.alert_rules import fires
from ztnms.core.policy import BUILTIN, Category, PolicySettings
from ztnms.modules.alerting import rules as ar
from ztnms.modules.discovery.engine import Budget, DiscoveryResult, discover
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog
from ztnms.modules.discovery.recording import RecordingAgent
from ztnms.modules.discovery.spec import load_base

ROOT = Path(__file__).resolve().parents[2]
REC = ROOT / "lab/recordings"
CAT = load_catalog(default_profiles_dir())
ALL = {c.value for c in Category}

TN = "librenms/ericsson-tn_tn.snmprec"
FICTITIOUS = "synthetic/ericsson-minilink-ficticio.snmprec"


def budget() -> Budget:
    return Budget(max_pdus=100_000, max_seconds=60, max_repetitions=25)


async def run(profile_id: str, recording: str) -> DiscoveryResult:
    tables = load_base(CAT.source) + list(CAT.get(profile_id).discover)
    return await discover(
        RecordingAgent(REC / recording), tables, enabled_parts=ALL, budget=budget()
    )


def by(res: DiscoveryResult, metric: str) -> dict[str, object]:
    return {i.instance: i for i in res.items if i.metric_key == metric}


def test_transport_radio_is_a_policy_category() -> None:
    assert Category.TRANSPORT_RADIO.value == "transport_radio"
    assert BUILTIN["discover_transport_radio"] is True
    s = PolicySettings(discover_transport_radio=False, interval_transport_radio_s=120)
    assert s.explicit() == {"discover_transport_radio": False, "interval_transport_radio_s": 120}


async def test_the_real_tn_shows_power_status_and_performance() -> None:
    res = await run("ericsson-minilink-tn", TN)
    assert res.errors == 0
    assert res.incomplete is None
    items = [i for i in res.items if i.category == "transport_radio"]
    assert len(items) == 25
    rx, tx = by(res, "radio.rx_power"), by(res, "radio.tx_power")
    assert len(rx) == 4
    assert len(by(res, "radio.tx_status")) == 4
    # value/10 dBm (the MIB's DESCRIPTION): raw -639 is -63.9 dBm
    assert rx["F2/2.1/1"].attrs["value_at_discovery"] == pytest.approx(-63.9)  # type: ignore[attr-defined]
    assert rx["F2/2.1/1"].unit == "dBm"  # type: ignore[attr-defined]
    # 255 is outside the MIB's range for the output power (Tx off): that radio has no Tx item
    assert "1/2.1/1" not in tx
    assert len(tx) == 3
    # a radio that is not transmitting (standby/off) is not recommended for Rx: it reads the floor
    assert rx["F2/1.1/1"].recommended
    assert rx["1/3.1/1"].recommended  # type: ignore[attr-defined]
    assert not rx["F2/2.1/1"].recommended
    assert not rx["1/2.1/1"].recommended  # type: ignore[attr-defined]
    # ES/SES/UAS/BBE per terminal and the bit pipe capacity (Kbps)
    assert {i.metric_key for i in items} >= {
        "radio.es", "radio.ses", "radio.uas", "radio.bbe", "radio.capacity", "radio.temperature",
    }  # fmt: skip
    assert {i.value_type for i in items if i.metric_key == "radio.ses"} == {"counter32"}


async def test_the_real_tn_has_no_acm_data_and_nothing_is_invented() -> None:
    res = await run("ericsson-minilink-tn", TN)
    metrics = {i.metric_key for i in res.items}
    assert not metrics & {"radio.acm_current", "radio.capacity_actual", "radio.carrier_status"}
    assert res.tables["xf_carrier"] == "absent"  # one probe, no error


async def test_the_fictitious_tn_reads_acm_and_capacity() -> None:
    res = await run("ericsson-minilink-tn", FICTITIOUS)
    assert res.errors == 0
    assert res.tables["xf_carrier"] != "absent"
    cur, cap = by(res, "radio.acm_current"), by(res, "radio.capacity_actual")
    assert set(cur) == set(cap) == {"carrier 1", "carrier 2"}
    # the device's own ceiling travels with the item (selected max ACM capacity)
    assert cap["carrier 1"].attrs["thresholds"] == {"warn_low": 800000.0}  # type: ignore[attr-defined]
    assert cap["carrier 1"].attrs["value_at_discovery"] == 480000.0  # type: ignore[attr-defined]
    assert cap["carrier 2"].attrs["value_at_discovery"] == 800000.0  # type: ignore[attr-defined]
    assert se.state_name("radio.acm_current", 13) == "acm128QAMStrong"
    assert se.state_name("radio.acm_current", 22) == "acm1024QAMStrong"
    assert se.state_name("radio.carrier_status", 3) == "up"


def test_acm_enumeration_has_the_36_profiles_of_the_mib() -> None:
    names = se.ENUMS["radio.acm_current"]
    assert sorted(names) == list(range(1, 37))
    assert names[1] == "acm4QAMStrong"
    assert names[3] == "acm4QAMLight"
    assert names[34] == "acm16384QAMStrong"
    assert names[36] == "acm16384QAMLight"
    assert len(set(names.values())) == 36


async def test_modulation_alert_exists_only_where_the_device_reports_a_ceiling() -> None:
    res = await run("ericsson-minilink-tn", FICTITIOUS)
    cap = by(res, "radio.capacity_actual")
    below = ar.device_rules("radio.capacity_actual", cap["carrier 1"].attrs)  # type: ignore[attr-defined]
    at_max = ar.device_rules("radio.capacity_actual", cap["carrier 2"].attrs)  # type: ignore[attr-defined]
    assert [r.key for r in below] == ["device:capacity-below-max"] == [r.key for r in at_max]
    assert fires(below[0], 480000.0, None, None)  # running under its ceiling: alert
    assert not fires(at_max[0], 800000.0, None, None)  # at the ceiling: quiet
    # no ceiling reported (or a metric that is not the capacity): no rule, the data decides
    assert ar.device_rules("radio.capacity_actual", {}) == []
    assert ar.device_rules("radio.capacity_actual", {"thresholds": {"warn_low": 0}}) == []
    assert ar.device_rules("radio.capacity", {"thresholds": {"warn_low": 800000}}) == []


async def test_radio_default_rules_judge_a_kind_of_metric() -> None:
    specs = {s.id: s for s in ar.load_defaults()}
    assert specs["radio-rx-low"].metric == "radio.rx_power"
    assert specs["radio-rx-low"].op == "lt"
    assert specs["radio-rx-lost"].severity == "critical"
    for rule_id in ("radio-tx-state", "radio-carrier-state"):
        assert specs[rule_id].op == "not_healthy"
        assert specs[rule_id].metric in se.HEALTHY
    assert se.HEALTHY["radio.tx_status"] == {"txOn", "txStandby"}  # standby is the normal spare


# --- optics of Raisecom and the Ericsson router go to the existing `optics` category -----------


async def test_raisecom_optics_reuse_the_optics_metrics() -> None:
    res = await run("raisecom-ros", "librenms/raisecom-ros.snmprec")
    assert res.errors == 0
    optics = [i for i in res.items if i.category == "optics"]
    assert len(optics) == 8
    assert {i.metric_key for i in optics} == {
        "optic.tx_power", "optic.rx_power", "optic.temperature", "optic.bias",
    }  # fmt: skip
    tx = by(res, "optic.tx_power")["tengigabitethernet1/1/1"]
    assert tx.attrs["value_at_discovery"] == pytest.approx(-3.316)  # type: ignore[attr-defined]
    assert tx.attrs["thresholds"]["alarm_low"] == pytest.approx(-8.996)  # type: ignore[attr-defined]
    assert by(res, "optic.temperature")["tengigabitethernet1/1/1"].unit == "C"  # type: ignore[attr-defined]
    # one item per (metric, instance): no table reads the same thing twice
    assert max(Counter((i.metric_key, i.instance) for i in optics).values()) == 1


async def test_ericsson_router_optics_reuse_the_optics_metrics_and_skip_the_unverified_bias() -> (
    None
):
    res = await run("ericsson-ipos", "librenms/ericsson-ipos_ssr8020.snmprec")
    assert res.errors == 0
    optics = [i for i in res.items if i.category == "optics"]
    assert len(optics) == 62
    metrics = {i.metric_key for i in optics}
    assert metrics == {"optic.tx_power", "optic.rx_power", "optic.temperature"}
    assert "optic.bias" not in metrics  # the MIB's unit (100 uA) contradicts the recording
    rx = [i for i in optics if i.metric_key == "optic.rx_power"]
    assert all(set(i.attrs["thresholds"]) == {"alarm_low", "alarm_high", "warn_low", "warn_high"}
               for i in rx)  # fmt: skip
    assert max(Counter((i.metric_key, i.instance) for i in optics).values()) == 1


async def test_huawei_and_cisco_optics_are_untouched_by_m11() -> None:
    res = await run("huawei-vrp", "librenms/vrp_ne8000-m8.snmprec")
    assert any(i.category == "optics" for i in res.items)
    ids = {t.id for t in CAT.get("huawei-vrp").discover}
    assert "hw_optical" in ids
    assert not ids & {"eri_optics", "ros_optics", "xf_radio"}


async def test_a_device_without_the_tables_costs_one_probe_each() -> None:
    """Recordings of other vendors lack the radio and optics tables: skipped quietly."""
    agent = RecordingAgent(REC / "synthetic/generic-linux.snmprec")
    ids = {"xf_radio", "xf_rau", "xf_term_perf", "xf_term_capacity", "xf_carrier"}
    tables = [t for t in CAT.get("ericsson-minilink-tn").discover if t.id in ids]
    res = await discover(agent, tables, enabled_parts=ALL, budget=budget())
    assert res.errors == 0
    assert res.incomplete is None
    assert {res.tables[t.id] for t in tables} == {"absent"}
    assert not res.items
    assert agent.pdus <= 2 * len(tables)
