"""Links inferred from interface descriptions (ADR-041): the pure parts."""

import re

import pytest
from pydantic import ValidationError

from ztnms.core.config import Settings
from ztnms.modules.topology import descriptors as d

PATTERN = re.compile(Settings().descriptor_pattern)
KNOWN = {"ZM982", "TA226", "ESTRM019"}


def test_find_pops_matches_only_known_whole_tokens() -> None:
    assert d.find_pops("UPLINK a ZM982", PATTERN, KNOWN) == ["ZM982"]
    assert d.find_pops("to zm982 via ta226", PATTERN, KNOWN) == [
        "ZM982",
        "TA226",
    ]  # case-insensitive
    assert d.find_pops("ZM982 ZM982", PATTERN, KNOWN) == ["ZM982"]  # distinct
    assert d.find_pops("XZM9821", PATTERN, KNOWN) == []  # not a whole token
    assert d.find_pops("ZM9820", PATTERN, KNOWN) == []  # a different (unknown) token
    assert d.find_pops("ZZ999 cliente", PATTERN, KNOWN) == []  # looks like one, is not a POP
    assert d.find_pops("", PATTERN, KNOWN) == []
    custom = re.compile(r"POP-([A-Z0-9]+)", re.I)
    assert d.find_pops("link POP-ta226 core", custom, KNOWN) == [
        "TA226"
    ]  # group 1 is the candidate


def test_interface_findings_rules() -> None:
    ifs = {
        "Gi0/0/1": {"alias": "UPLINK a ZM982", "descr": "GigabitEthernet0/0/1", "type": 6},
        "Gi0/0/2": {"alias": "entre ZM982 y TA226", "type": 6},  # ambiguous: skipped
        "Gi0/0/3": {"alias": "local ESTRM019", "type": 6},  # the node's own POP: skipped
        "Gi0/0/4": {"alias": "", "descr": "TA226-core", "type": 6},  # description only
        "Lo0": {"alias": "ZM982", "type": 24},  # loopback never links
        "Gi0/0/5": {"alias": "sin nada", "type": 6},
    }
    found, ambiguous = d.interface_findings(ifs, PATTERN, KNOWN, ["alias", "descr"], "ESTRM019")
    assert {(f.local_if, f.matched, f.field) for f in found} == {
        ("Gi0/0/1", "ZM982", "alias"),
        ("Gi0/0/4", "TA226", "descr"),
    }
    assert ambiguous == 1
    only_alias, _ = d.interface_findings(ifs, PATTERN, KNOWN, ["alias"], "ESTRM019")
    assert [f.local_if for f in only_alias] == ["Gi0/0/1"]  # fields are configurable
    assert d.CONFIDENCE["alias"] > d.CONFIDENCE["descr"]
    assert max(d.CONFIDENCE.values()) < 1.0  # always below LLDP


def test_settings_validate_the_pattern_and_the_fields() -> None:
    assert Settings(descriptor_pattern=r"POP-([A-Z0-9]+)").descriptor_pattern
    for bad in ("(", "(a+)+$", "x" * 301, ""):
        with pytest.raises(ValidationError):
            Settings(descriptor_pattern=bad)
    assert Settings(descriptor_fields=" alias , descr ").descriptor_fields == "alias,descr"
    for bad in ("", "name", "alias,oops"):
        with pytest.raises(ValidationError):
            Settings(descriptor_fields=bad)
