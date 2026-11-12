import pytest

from ztnms.modules.mibdb.resolver import MibIndex, MibNode, ResolveError, parse_oid
from ztnms.modules.mibdb.sources import dedupe_definitions


def node(module: str, name: str, oid: str, **kw) -> MibNode:  # type: ignore[no-untyped-def]
    return MibNode(None, module, name, parse_oid(oid), kw.pop("kind", "objecttype"), **kw)


@pytest.fixture
def index() -> MibIndex:
    return MibIndex.build(
        [
            (node("SNMPv2-SMI", "mib-2", "1.3.6.1.2.1", kind="objectidentity"), ("", False)),
            (node("SNMPv2-SMI", "enterprises", "1.3.6.1.4.1", kind="objectidentity"), ("", False)),
            (node("RFC1213-MIB", "ifDescr", "1.3.6.1.2.1.2.2.1.2"), ("", False)),
            (
                node("IF-MIB", "ifDescr", "1.3.6.1.2.1.2.2.1.2", nodetype="column"),
                ("200006140000Z", False),
            ),
            (
                node("IF-MIB", "ifOperStatus", "1.3.6.1.2.1.2.2.1.8", enum={"up": 1, "down": 2}),
                ("2000", False),
            ),
        ]
    )


def test_longest_prefix_and_preferred_module(index: MibIndex) -> None:
    r = index.resolve("1.3.6.1.2.1.2.2.1.2.3")
    assert r.label == "IF-MIB::ifDescr.3"  # SMIv2 module with LAST-UPDATED wins over RFC1213-MIB
    assert r.instance == (3,)
    assert index.resolve(".1.3.6.1.2.1.2.2.1.8.7").enum_label(1) == "up"
    vendor = index.resolve("1.3.6.1.4.1.2011.5.25.31")
    assert vendor.label == "SNMPv2-SMI::enterprises.2011.5.25.31"
    assert index.resolve("1.0.8802.1.1.2").label == "iso.0.8802.1.1.2"  # no module: ASN.1 root


def test_round_trip(index: MibIndex) -> None:
    for oid in (
        "1.3.6.1.2.1.2.2.1.2.3",
        "1.3.6.1.4.1.2011.2.23",
        "1.0.8802.1.1.2.1.4.1.1.9.0.5.1",
        "2.5",
    ):
        assert index.to_oid(index.resolve(oid).label) == oid
    assert index.to_oid("ifDescr.10") == "1.3.6.1.2.1.2.2.1.2.10"
    assert index.to_oid("RFC1213-MIB::ifDescr") == "1.3.6.1.2.1.2.2.1.2"


@pytest.mark.parametrize("bad", ["", "abc", "1..2", "1.-2", "9.1"])
def test_errors(index: MibIndex, bad: str) -> None:
    with pytest.raises(ResolveError):
        index.to_oid(bad) if bad and not bad[0].isdigit() else index.resolve(bad)


def test_duplicate_definitions_are_renamed_once() -> None:
    text = (
        "X-MIB DEFINITIONS ::= BEGIN\n"
        "  fw OBJECT IDENTIFIER ::= { enterprises 1 }\n"
        '  a OBJECT-TYPE SYNTAX OBJECT IDENTIFIER DESCRIPTION "dup OBJECT IDENTIFIER here"\n'
        "  USG1 OBJECT IDENTIFIER ::= { fw 1 }\n"
        "  USG1    OBJECT IDENTIFIER ::= { fw 2 }\n"
        "  SYNTAX OBJECT IDENTIFIER\n"
        "  SYNTAX OBJECT IDENTIFIER\n"
        "END\n"
    )
    fixed, renamed = dedupe_definitions(text)
    assert renamed == ["USG1"]
    assert "USG1-ztdup2    OBJECT IDENTIFIER ::= { fw 2 }" in fixed
    assert fixed.count("SYNTAX OBJECT IDENTIFIER") == 3
