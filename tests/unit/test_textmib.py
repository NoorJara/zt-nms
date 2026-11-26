"""Resolve OIDs from MIB text (profile checks for MIBs that do not compile)."""

from __future__ import annotations

from pathlib import Path

from ztnms.modules.discovery import textmib

VENDOR = """
VENDOR-MIB DEFINITIONS ::= BEGIN
IMPORTS enterprises FROM SNMPv2-SMI;
acme MODULE-IDENTITY
    DESCRIPTION "Example only: ::= { wrong 9 } must never be read as the identity"
    ::= { enterprises 99 }
acmeObjects OBJECT IDENTIFIER ::= { acme 1 }
-- acmeCommented OBJECT IDENTIFIER ::= { acme 77 }
acmeFanTable OBJECT-TYPE
    SYNTAX SEQUENCE OF AcmeFanEntry
    ::= { acmeObjects 4 }
acmeFanEntry OBJECT-TYPE
    SYNTAX AcmeFanEntry
    ::= { acmeFanTable 1 }
acmeFanState OBJECT-TYPE
    SYNTAX INTEGER
    ::= { acmeFanEntry 2 }
END
"""


def test_resolution_follows_parents_and_ignores_strings_and_comments() -> None:
    defs = textmib.parse(VENDOR)
    assert textmib.resolve("acme", defs) == "1.3.6.1.4.1.99"
    assert textmib.resolve("acmeFanTable", defs) == "1.3.6.1.4.1.99.1.4"
    assert textmib.resolve("acmeFanEntry", defs) == "1.3.6.1.4.1.99.1.4.1"
    assert "acmeCommented" not in defs


def test_an_unknown_parent_is_not_guessed() -> None:
    defs = textmib.parse("x OBJECT IDENTIFIER ::= { missingParent 3 }")
    assert textmib.resolve("x", defs) is None
    assert textmib.resolve("nope", defs) is None


def test_column_names_follow_the_entry(tmp_path: Path) -> None:
    (tmp_path / "VENDOR-MIB").write_text(VENDOR)
    defs = textmib.load_with_imports([tmp_path], "VENDOR-MIB")
    assert textmib.column_names("acmeFanTable", {"state": 2, "gone": 9}, defs) == {
        "state": "acmeFanState"
    }
    assert textmib.column_names("acmeMissing", {"x": 1}, defs) == {}


def test_imports_are_followed_across_files(tmp_path: Path) -> None:
    (tmp_path / "BASE-MIB").write_text("base OBJECT IDENTIFIER ::= { enterprises 7 }")
    (tmp_path / "TOP-MIB").write_text(
        "IMPORTS base FROM BASE-MIB;\ntop OBJECT IDENTIFIER ::= { base 2 }"
    )
    defs = textmib.load_with_imports([tmp_path], "TOP-MIB")
    assert textmib.resolve("top", defs) == "1.3.6.1.4.1.7.2"
