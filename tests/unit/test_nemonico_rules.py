"""POP mnemonic extraction (ADR-037/040): the engine is generic; the rules are data."""

import pytest

from ztnms.core import nemonico_rules as nr
from ztnms.core.models import NemonicoRule


def rule(**kw: object) -> NemonicoRule:
    base: dict[str, object] = {
        "position": 100,
        "name": "r",
        "enabled": True,
        "match_vendor": None,
        "match_role": None,
        "strategy": "last_segment",
        "separator": "-",
        "segment_from_end": 1,
        "pattern": None,
        "validate_pattern": "^[A-Z]{1,6}[0-9]{1,5}$",
    }
    return NemonicoRule(**{**base, **kw})


ACCESS = rule(name="access", match_vendor="ericsson")
ATN = rule(name="atn", match_vendor="huawei", match_role="acceso")
PE = rule(name="pe", match_vendor="huawei", match_role="PE", strategy="column_only")
RULES = [ACCESS, ATN, PE]


def test_last_segment_for_access_devices() -> None:
    # synthetic hostnames shaped like the real convention (no company data)
    r = nr.extract(RULES, hostname="CSG-0000-XX-LUGAR-PCS-ZZ901", vendor="Ericsson", role="acceso")
    assert (r.status, r.nemonico, r.source, r.rule) == ("ok", "ZZ901", "regla", "access")
    r = nr.extract(RULES, hostname="cab1-950b-l-cda-lugar-zz906", vendor="Huawei", role="acceso")
    assert (r.status, r.nemonico, r.rule) == ("ok", "ZZ906", "atn")
    r = nr.extract(RULES, hostname="CSG-1-ZZTEST019", vendor="Ericsson")
    assert r.nemonico == "ZZTEST019"  # five letters + three digits is a valid shape


def test_a_segment_that_is_not_a_mnemonic_is_refused() -> None:
    r = nr.extract(RULES, hostname="CSG-0000-XX-LUGAR-ZZ901-PCS", vendor="Ericsson")
    assert (r.status, r.nemonico) == ("invalid", None)
    assert "PCS" in r.reason
    assert (
        nr.extract(RULES, hostname="CSG-1-ZM-982", vendor="Ericsson").status == "invalid"
    )  # "982"


def test_column_beats_rules_and_column_only_rules_need_it() -> None:
    r = nr.extract(RULES, hostname="CSG-1-AB123", vendor="Ericsson", column=" zz904 ")
    assert (r.nemonico, r.source) == ("ZZ904", "columna")
    bad = nr.extract(RULES, hostname="x-ZZ901", vendor="Ericsson", column="not a code!")
    assert (bad.status, bad.source) == ("invalid", "columna")  # a bad column is never replaced
    pe = nr.extract(RULES, hostname="PE-RAN-CIUDAD-001", vendor="Huawei", role="PE")
    assert (pe.status, pe.nemonico) == ("none", None)
    assert "columna" in pe.reason
    assert (
        nr.extract(RULES, hostname="x", vendor="Huawei", role="PE", column="ZZTEST019").nemonico
        == "ZZTEST019"
    )


def test_matching_order_disabled_and_missing_rules() -> None:
    generic = rule(name="generic")
    assert nr.extract([ACCESS, generic], hostname="a-b-ZZ901", vendor="Ericsson").rule == "access"
    assert nr.extract([ACCESS, generic], hostname="a-b-ZZ901", vendor="Cisco").rule == "generic"
    off = rule(name="off", enabled=False)
    assert nr.extract([off], hostname="a-ZZ901").status == "none"
    assert nr.extract([], hostname="a-ZZ901").status == "none"
    assert nr.extract([ACCESS], hostname="a-ZZ901", vendor="Cisco").status == "none"  # no match
    assert nr.matches(ATN, "HUAWEI Technologies", "Acceso")  # contains, case-insensitive
    assert not nr.matches(ATN, "Huawei", "PE")


def test_hostnames_without_the_needed_shape_do_not_invent_a_mnemonic() -> None:
    for name in ("", "   ", None, "ZZ901", "----"):
        assert nr.extract([ACCESS], hostname=name, vendor="Ericsson").status == "none", name
    second = rule(name="second", segment_from_end=2)
    assert nr.extract([second], hostname="a-ZZ901-PCS").nemonico == "ZZ901"
    assert nr.extract([second], hostname="ZZ901-PCS").status == "none"  # too few segments
    dot = rule(name="dot", separator=".")
    assert nr.extract([dot], hostname="r1.site.zz901").nemonico == "ZZ901"


def test_regex_strategy() -> None:
    rx = rule(name="rx", strategy="regex", pattern=r"^pe-(?P<pop>[a-z]+\d+)-")
    assert nr.extract([rx], hostname="PE-ZZ901-core1").nemonico == "ZZ901"
    assert nr.extract([rx], hostname="other").status == "none"
    plain = rule(name="plain", strategy="regex", pattern=r"([a-z]{2}\d{3})$")  # first group
    assert nr.extract([plain], hostname="router-zz906").nemonico == "ZZ906"
    shape = rule(name="shape", strategy="regex", pattern=r"-(\w+)$")
    assert nr.extract([shape], hostname="a-core").status == "invalid"  # "CORE" has no digits


def test_rule_definitions_are_checked() -> None:
    ok = {
        "name": "n",
        "strategy": "last_segment",
        "separator": "-",
        "segment_from_end": 1,
        "pattern": None,
        "validate_pattern": "^[A-Z]+$",
    }
    nr.check_rule(**ok)
    for change in (
        {"name": " "},
        {"strategy": "magic"},
        {"segment_from_end": 0},
        {"segment_from_end": 21},
        {"separator": ""},
        {"validate_pattern": "("},
        {"validate_pattern": ""},
        {"validate_pattern": "(a+)+$"},  # catastrophic backtracking
        {"validate_pattern": "x" * 201},
        {"strategy": "regex", "pattern": None},
        {"strategy": "regex", "pattern": "(a*)*b"},
    ):
        with pytest.raises(nr.RuleError):
            nr.check_rule(**{**ok, **change})
