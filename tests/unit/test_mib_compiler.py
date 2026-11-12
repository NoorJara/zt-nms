"""Compiling MIBs: the shipped IETF set compiles completely, and a batch with broken or incomplete
modules still compiles the rest and says exactly what failed and why."""

from pathlib import Path

from ztnms.modules.mibdb.compiler import COMPILED, FAILED, MISSING_DEPS, PARTIAL, compile_modules
from ztnms.modules.mibdb.sources import from_files
from ztnms.modules.mibdb.store import builtin_names, compile_builtin, convert

IETF = Path(__file__).resolve().parents[2] / "mibs" / "ietf"

ACME_SMI = """ACME-SMI DEFINITIONS ::= BEGIN
IMPORTS MODULE-IDENTITY, OBJECT-TYPE, enterprises, Integer32 FROM SNMPv2-SMI
        TEXTUAL-CONVENTION FROM SNMPv2-TC;
acme MODULE-IDENTITY
    LAST-UPDATED "202611110000Z" ORGANIZATION "ACME" CONTACT-INFO "none"
    DESCRIPTION "ACME root" ::= { enterprises 99999 }
AcmeState ::= TEXTUAL-CONVENTION
    STATUS current DESCRIPTION "state" SYNTAX INTEGER { normal(1), fault(2) }
END
"""
ACME_SYS = """ACME-SYSTEM-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE, Integer32 FROM SNMPv2-SMI
        acme, AcmeState FROM ACME-SMI;
acmeCpu OBJECT-TYPE SYNTAX Integer32 UNITS "%" MAX-ACCESS read-only STATUS current
    DESCRIPTION "CPU load" ::= { acme 1 }
acmeState OBJECT-TYPE SYNTAX AcmeState MAX-ACCESS read-only STATUS current
    DESCRIPTION "state" ::= { acme 2 }
END
"""
NEEDS_MISSING = """ACME-OPTICS-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE, Integer32 FROM SNMPv2-SMI
        acme FROM ACME-SMI
        AcmeDbm FROM ACME-TC-MIB;
acmeRx OBJECT-TYPE SYNTAX AcmeDbm MAX-ACCESS read-only STATUS current
    DESCRIPTION "rx" ::= { acme 3 }
END
"""
BROKEN = """ACME-BROKEN-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI
this is not ASN.1 at all {{{
END
"""


def test_shipped_set_compiles_completely() -> None:
    results = compile_builtin(IETF)
    assert set(results) == set(builtin_names(IETF))
    bad = {n: (r.status, r.error, r.missing) for n, r in results.items() if r.status != COMPILED}
    assert bad == {}
    _, objects, notifications = convert("IF-MIB", results["IF-MIB"].data or {})
    by_name = {o["name"]: o for o in objects}
    assert by_name["ifOperStatus"]["enum_values"]["up"] == 1
    assert by_name["ifEntry"]["index_cols"] == [
        {"module": "IF-MIB", "object": "ifIndex", "implied": False}
    ]
    assert by_name["ifXEntry"]["augments"] == "IF-MIB::ifEntry"
    assert by_name["ifInOctets"]["base_type"] == "Counter32"
    assert by_name["ifDescr"]["description"]  # genTexts
    assert {n["name"] for n in notifications} >= {"linkUp", "linkDown"}


def test_batch_with_bad_modules_still_compiles_the_rest() -> None:
    found = from_files(
        [
            ("vendor/acme-smi.txt", ACME_SMI.encode()),  # file names unrelated to module names
            ("vendor/sys.my", ACME_SYS.encode()),
            ("vendor/optics.mib", NEEDS_MISSING.encode()),
            ("vendor/broken.mib", BROKEN.encode()),
        ]
    )
    results = compile_modules(found.modules, found.modules, fallback_dirs=[IETF])
    assert results["ACME-SMI"].status == COMPILED
    assert results["ACME-SYSTEM-MIB"].status == COMPILED  # dependency found in another file
    assert results["ACME-BROKEN-MIB"].status == FAILED
    assert results["ACME-BROKEN-MIB"].error
    optics = results["ACME-OPTICS-MIB"]
    assert optics.status in (PARTIAL, MISSING_DEPS)
    assert optics.missing == ["ACME-TC-MIB"]

    _, objects, _ = convert("ACME-SYSTEM-MIB", results["ACME-SYSTEM-MIB"].data or {})
    by_name = {o["name"]: o for o in objects}
    assert by_name["acmeCpu"]["oid"] == "1.3.6.1.4.1.99999.1"
    assert by_name["acmeCpu"]["units"] == "%"
    assert by_name["acmeState"]["syntax_type"] == "AcmeState"
    assert by_name["acmeState"]["syntax_module"] == "ACME-SMI"  # TC resolved through IMPORTS
