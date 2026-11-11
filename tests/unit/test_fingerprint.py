"""Fingerprint engine and profile loader (no network)."""

import shutil
import textwrap
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from tests.profile_cases import PROFILES, real_catalog
from ztnms.modules.discovery.fingerprint import (
    SYS_DESCR,
    SYS_OBJECT_ID,
    FingerprintError,
    fingerprint,
)
from ztnms.modules.discovery.profiles import ProfileError, default_profiles_dir, load_catalog
from ztnms.modules.discovery.validate import validate_catalog


class FakeAgent:
    def __init__(self, values: Mapping[str, Any]) -> None:
        self.values = dict(values)
        self.requests: list[list[str]] = []

    async def get(self, oids: Sequence[str]) -> Mapping[str, Any]:
        self.requests.append(list(oids))
        return {oid: self.values.get(oid) for oid in oids}


def agent(oid: str, descr: str, **extra: Any) -> FakeAgent:
    return FakeAgent({SYS_OBJECT_ID: oid, SYS_DESCR: descr, **extra})


async def test_huawei_atn_and_cx_by_naming_convention_are_flagged_unvalidated() -> None:
    atn = await fingerprint(
        agent(
            "1.3.6.1.4.1.2011.2.999.1",
            "Huawei Versatile Routing Platform Software\n"
            "VRP (R) software, Version 8.180 (ATN 910C-B V300R007C00SPC100)",
        ),
        real_catalog(),
    )
    assert (atn.vendor, atn.family, atn.os_version, atn.os_release) == (
        "Huawei",
        "atn",
        "8.180",
        "V300R007C00SPC100",
    )
    assert atn.family_validated is False
    cx = await fingerprint(
        agent(
            "1.3.6.1.4.1.2011.2.999.2",
            "Huawei Versatile Routing Platform Software\n"
            "VRP (R) software, Version 8.190 (CX600-X8A V800R011C00)",
        ),
        real_catalog(),
    )
    assert cx.family == "ne40e"  # CX600 is the NE40E line; generic CX after it
    assert cx.os_version == "8.190"


async def test_huawei_non_vrp_falls_back_to_generic_with_vendor() -> None:
    fp = await fingerprint(
        agent("1.3.6.1.4.1.2011.2.25.1", "OptiX RTN 950 V100R015"), real_catalog()
    )
    assert fp.profile_id == "generic"
    assert fp.vendor == "Huawei"


async def test_unknown_enterprise() -> None:
    fp = await fingerprint(agent("1.3.6.1.4.1.424242.1", "Mystery box"), real_catalog())
    assert fp.profile_id == "generic"
    assert fp.vendor == "Desconocido (enterprise 424242)"


async def test_raisecom_ros_vs_legacy_by_probe_and_pdu_count() -> None:
    ros = agent(
        "1.3.6.1.4.1.8886.23.191",
        "ROS_.RAX711-C-R.2020614.(null)",
        **{"1.3.6.1.4.1.8886.60.131.1.1.1.0": "ROS_6.2.0_20200614"},
    )
    fp = await fingerprint(ros, real_catalog())
    assert (fp.profile_id, fp.os_version, fp.pdus) == ("raisecom-ros", "6.2.0", 2)
    legacy = agent(
        "1.3.6.1.4.1.8886.18.4.10",
        "ROAP  Version ISCOM5508-EPSC_ROAP_2.61.3(a)_20161019.(Compiled Oct 19 2016)",
    )
    fp = await fingerprint(legacy, real_catalog())
    assert (fp.profile_id, fp.model, fp.os_version) == (
        "raisecom-legacy",
        "ISCOM5508-EPSC",
        "2.61.3(a)",
    )


async def test_no_probe_pdu_when_no_candidate_needs_it() -> None:
    a = agent(
        "1.3.6.1.4.1.2011.2.23.291",
        "S5720-56C-PWR-EI-AC Huawei Versatile Routing Platform Software",
    )
    fp = await fingerprint(a, real_catalog())
    assert fp.pdus == 1
    assert len(a.requests) == 1


async def test_cisco_ios_vs_iosxe_exclusion() -> None:
    ios = await fingerprint(
        agent(
            "1.3.6.1.4.1.9.1.1",
            "Cisco IOS Software, C2960 Software (C2960-LANBASEK9-M), Version 15.0(2)SE, RELEASE",
        ),
        real_catalog(),
    )
    xe = await fingerprint(
        agent(
            "1.3.6.1.4.1.9.1.2",
            "Cisco IOS Software [Cupertino], Catalyst L3 Switch Software (CAT9K_IOSXE), "
            "Version 17.9.4, RELEASE",
        ),
        real_catalog(),
    )
    assert (ios.profile_id, ios.os_version) == ("cisco-ios", "15.0(2)SE")
    assert xe.profile_id == "cisco-iosxe"


async def test_missing_sys_object_id_is_an_error() -> None:
    with pytest.raises(FingerprintError):
        await fingerprint(FakeAgent({SYS_DESCR: "x"}), real_catalog())


# --- loader errors ------------------------------------------------------------------------------


def _write(tmp: Path, name: str, body: str) -> None:
    (tmp / name).write_text(textwrap.dedent(body))


def _fallback(tmp: Path) -> None:
    _write(tmp, "generic.yaml", "id: generic\npriority: 0\nenterprises: {9: Cisco}\n")


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ("id: xx\nvendor: X\nmatch: {sys_descr_regex: ['(']}\n", "invalid regex"),
        ("id: xx\nvendor: X\nmatch: {probe_exists: [p]}\n", "undefined probe"),
        ("id: xx\nvendor: X\nmatch: {sys_object_id_prefix: [abc]}\n", "numeric OID"),
        (
            "id: xx\nvendor: X\nmatch: {sys_object_id: [1.3.6]}\n"
            "extract: [{from: sys_descr, regex: '(?P<colour>x)'}]\n",
            "unknown extract field",
        ),
        ("id: xx\nvendor: X\nmatch: {sys_object_id: [1.3.6]}\nunknown_key: 1\n", "Extra inputs"),
        ("id: xx\nvendor: X\n", "fallback and must have priority 0"),
    ],
)
def test_invalid_profiles_name_the_file(tmp_path: Path, body: str, msg: str) -> None:
    _fallback(tmp_path)
    _write(tmp_path, "broken.yaml", body)
    with pytest.raises(ProfileError, match=msg) as info:
        load_catalog(tmp_path)
    assert "broken.yaml" in str(info.value)


def test_duplicate_ids_and_missing_fallback(tmp_path: Path) -> None:
    _write(tmp_path, "a.yaml", "id: same\nvendor: A\nmatch: {sys_object_id: [1.3.6.1]}\n")
    with pytest.raises(ProfileError, match="no fallback"):
        load_catalog(tmp_path)
    _fallback(tmp_path)
    _write(tmp_path, "b.yaml", "id: same\nvendor: B\nmatch: {sys_object_id: [1.3.6.2]}\n")
    with pytest.raises(ProfileError, match="duplicate profile id"):
        load_catalog(tmp_path)


# --- vendor-agnostic design: new vendor = YAML + recording, no code ----------------------------

ACME_PROFILE = """\
id: acme-os
vendor: ACME Networks
os: AcmeOS
priority: 50
match:
  sys_object_id_prefix: ["1.3.6.1.4.1.99999"]
  sys_descr_regex: ["AcmeOS"]
probes:
  serial: 1.3.6.1.4.1.99999.1.2.0
extract:
  - {from: sys_descr, regex: "AcmeOS (?P<os_version>[\\\\d.]+) on (?P<model>[\\\\w-]+)"}
families:
  - id: edge
    label: ACME Edge
    match: {sys_descr_regex: ["\\\\bEDGE-"]}
validation:
  - recording: acme/edge-200.snmprec
    expect: {vendor: ACME Networks, family: edge, model: EDGE-200, os_version: "4.2.1"}
"""

ACME_RECORDING = """\
1.3.6.1.2.1.1.1.0|4|AcmeOS 4.2.1 on EDGE-200
1.3.6.1.2.1.1.2.0|6|1.3.6.1.4.1.99999.10.200
1.3.6.1.2.1.1.3.0|67|123456
1.3.6.1.2.1.1.5.0|4|acme-edge-lab
1.3.6.1.4.1.99999.1.2.0|4|SN-0001
"""


async def test_new_vendor_needs_only_a_yaml_and_a_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1) A copy of the shipped profiles + ONE new YAML file. No Python is written or changed.
    profiles = tmp_path / "profiles"
    shutil.copytree(PROFILES, profiles)
    (profiles / "acme-os.yaml").write_text(ACME_PROFILE)
    # 2) ONE test recording in the snmpsim format the lab uses.
    recordings = tmp_path / "recordings"
    (recordings / "acme").mkdir(parents=True)
    (recordings / "acme" / "edge-200.snmprec").write_text(ACME_RECORDING)

    # The product finds the profile through its normal configuration (ZTNMS_PROFILES_DIR).
    monkeypatch.setenv("ZTNMS_PROFILES_DIR", str(profiles))
    catalog = load_catalog(default_profiles_dir())
    assert catalog.get("acme-os") is not None

    # Its validation block passes, and every shipped profile still classifies its devices.
    results = await validate_catalog(catalog, recordings)
    acme = [r for r in results if r.profile_id == "acme-os"]
    assert len(acme) == 1
    assert acme[0].ok, acme[0].problems
    assert acme[0].result is not None
    assert acme[0].result.vendor == "ACME Networks"

    # Before the YAML existed, the same device was only "generic / unknown enterprise".
    from ztnms.modules.discovery.recording import RecordingAgent

    before = await fingerprint(
        RecordingAgent(recordings / "acme" / "edge-200.snmprec"), real_catalog()
    )
    assert before.profile_id == "generic"
    assert before.vendor == "Desconocido (enterprise 99999)"


def test_engine_code_has_no_vendor_names() -> None:
    """The engine must stay vendor-agnostic: vendor knowledge lives only in YAML."""
    import ztnms.modules.discovery as discovery

    code = "".join(p.read_text().lower() for p in Path(discovery.__file__).parent.glob("*.py"))
    for vendor in ("huawei", "cisco", "raisecom", "ericsson", "vrp", "2011"):
        assert vendor not in code, vendor
