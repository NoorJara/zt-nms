"""Interface selection by description (ifAlias): include / exclude texts, any / all, and what
happens to an interface without a description. Pure logic of ``monpolicy.Match``."""

from ztnms.core.monpolicy import Match, alias_match, alias_passes, split_texts


def _m(**kw: object) -> Match:
    return Match.model_validate(kw)


def test_include_any_and_exclude() -> None:
    m = _m(alias_include=["UPLINK", "TRONCAL"], alias_exclude=["RESERVA"])
    assert alias_passes(m, "uplink a Core-1")  # case-insensitive substring
    assert alias_passes(m, "TRONCAL norte")
    assert not alias_passes(m, "UPLINK RESERVA")  # excluded wins over included
    assert not alias_passes(m, "cliente fibra")  # matches no inclusion


def test_include_all_requires_every_text() -> None:
    m = _m(alias_include=["UPLINK", "10G"], alias_mode="all")
    assert alias_passes(m, "UPLINK 10G a core")
    assert not alias_passes(m, "UPLINK 1G a core")
    assert alias_passes(_m(alias_include=["UPLINK", "10G"], alias_mode="any"), "UPLINK 1G")


def test_interfaces_without_description_are_told_apart() -> None:
    assert alias_passes(_m(), "")  # no criteria: everything passes
    assert not alias_passes(_m(alias_include=["UPLINK"]), "")  # it cannot match an inclusion
    assert alias_passes(_m(alias_include=["UPLINK"], alias_empty="include"), "   ")
    assert not alias_passes(_m(alias_exclude=["RESERVA"], alias_empty="exclude"), "")
    assert alias_passes(_m(alias_exclude=["RESERVA"]), "")  # only exclusions: no description passes


def test_form_parsing_and_old_rules_keep_their_meaning() -> None:
    form = {
        "alias_include_interfaces": "UPLINK, TRONCAL\nCORE;",
        "alias_exclude_interfaces": "RESERVA",
        "alias_mode_interfaces": "all",
        "alias_empty_interfaces": "include",
    }
    got = alias_match(form, "_interfaces")
    assert got == {
        "alias_include": ["UPLINK", "TRONCAL", "CORE"],
        "alias_mode": "all",
        "alias_exclude": ["RESERVA"],
        "alias_empty": "include",
    }
    assert alias_match({}, "_interfaces") == {}  # nothing typed: nothing added
    assert split_texts(" a , b ;; c ") == ["a", "b", "c"]
    old = Match.model_validate({"select": "all", "only_up": True})  # a rule saved before
    assert old.alias_include == []
    assert alias_passes(old, "anything")
