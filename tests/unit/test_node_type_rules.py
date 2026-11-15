"""Node types suggested by the Huawei profile families (PE, ACSR, ATN). Synthetic sysDescr lines are
marked as such: only the NetEngine 8000 M8 case comes from a real recording."""

import pytest

from tests.profile_cases import RECORDINGS, real_catalog
from tests.unit.test_fingerprint import agent
from ztnms.modules.discovery.fingerprint import fingerprint
from ztnms.modules.discovery.recording import RecordingAgent

VRP = "Huawei Versatile Routing Platform Software\nVRP (R) software, Version {v} ({model} {rel})"


def _descr(model: str, version: str = "8.180", rel: str = "V800R011C00SPC607") -> str:
    return VRP.format(v=version, model=model, rel=rel)


async def test_netengine_8000_m8_from_a_real_recording_is_pe() -> None:
    fp = await fingerprint(
        RecordingAgent(RECORDINGS / "librenms" / "vrp_ne8000-m8.snmprec"), real_catalog()
    )
    assert (fp.family, fp.node_type) == ("ne8000", "PE")


async def test_the_real_ne40e_recording_stays_untyped() -> None:
    # its sysDescr has no model (it is really a CX): nothing says PE, so nothing is suggested
    fp = await fingerprint(
        RecordingAgent(RECORDINGS / "librenms" / "vrp_ne.snmprec"), real_catalog()
    )
    assert (fp.family, fp.node_type) == ("ne40e", None)


@pytest.mark.parametrize(
    ("oid", "descr", "family", "expected"),
    [  # SYNTHETIC sysDescr lines (naming conventions): none comes from a real device
        ("1.3.6.1.4.1.2011.2.360.1", _descr("NetEngine 8000 M14"), "ne8000", "PE"),
        ("1.3.6.1.4.1.2011.2.360.1", _descr("NetEngine 8000 M8"), "ne8000", "PE"),
        ("1.3.6.1.4.1.2011.2.360.1", _descr("NetEngine 8000 F1A"), "ne8000", None),  # not mapped
        ("1.3.6.1.4.1.2011.2.62.30", _descr("NE40E"), "ne40e", "PE"),
        ("1.3.6.1.4.1.2011.2.62.30", _descr("CX600"), "ne40e", None),  # a CX600 stays untyped
        ("1.3.6.1.4.1.2011.2.999.1", _descr("ACSR 6274"), "acsr", "ACSR"),
        ("1.3.6.1.4.1.2011.2.999.1", _descr("ACSR 6204"), "acsr", "ACSR"),
        ("1.3.6.1.4.1.2011.2.999.1", _descr("ATN 910C-B"), "atn", "ATN"),
    ],
)
async def test_family_and_suggested_type(
    oid: str, descr: str, family: str, expected: str | None
) -> None:
    fp = await fingerprint(agent(oid, descr), real_catalog())
    assert (fp.family, fp.node_type) == (family, expected)


def test_the_rules_are_declared_unvalidated_where_nothing_real_backs_them() -> None:
    families = {
        f.id: f for p in real_catalog().profiles if p.id == "huawei-vrp" for f in p.families
    }
    assert families["acsr"].validated is False  # assumed pattern, no real ACSR yet
    assert families["atn"].node_type == "ATN"
    assert families["ne8000"].node_type is None  # the wide family does not map as a whole
    assert [r.type for r in families["ne8000"].node_types] == ["PE"]
