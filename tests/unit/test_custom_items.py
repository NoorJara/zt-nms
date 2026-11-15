"""Commit 5: validation of operator-defined OID items and the coverage table (no network, no DB)."""

import pytest

from ztnms.core import custom_items as ci
from ztnms.modules.discovery import capabilities as cap
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog
from ztnms.modules.discovery.spec import load_base


def test_validate_accepts_a_numeric_oid_and_normalises() -> None:
    spec = ci.validate(" Carga CPU 1 ", ".1.3.6.1.2.1.25.3.3.1.2", "gauge", "%", "60")
    assert spec.oid == "1.3.6.1.2.1.25.3.3.1.2"
    assert spec.metric_key == "custom.carga_cpu_1"
    assert (spec.unit, spec.interval_s) == ("%", 60)


@pytest.mark.parametrize(
    ("name", "oid", "vtype", "interval", "fragment"),
    [
        ("", "1.3.6.1.2.1.1.3", "gauge", "60", "nombre"),
        ("x", "sysUpTime.0", "gauge", "60", "OID"),
        ("x", "1.3", "gauge", "60", "OID"),
        ("x", "1.3.6.1.2.1.1.3", "float", "60", "Tipo"),
        ("x", "1.3.6.1.2.1.1.3", "gauge", "abc", "intervalo"),
        ("x", "1.3.6.1.2.1.1.3", "gauge", "5", "intervalo"),
    ],
)
def test_validate_rejects_with_a_reason(
    name: str, oid: str, vtype: str, interval: str, fragment: str
) -> None:
    with pytest.raises(ci.CustomItemError) as exc:
        ci.validate(name, oid, vtype, "", interval)
    assert fragment.lower() in str(exc.value).lower()


def test_coverage_marks_gaps_and_cli() -> None:
    catalog = load_catalog(default_profiles_dir())
    table = cap.coverage(catalog, load_base(catalog.source), ["(sin vendor)"])
    assert table["procesos"]["(sin vendor)"].state == "no"  # no profile covers it
    assert table["eigrp"]["(sin vendor)"].state == "no"
    assert table["lldp"]["(sin vendor)"].state == "cli"
    assert table["cpu"]["(sin vendor)"].state in {"yes", "unknown"}
    assert set(cap.GAP_CATEGORY) == {k for k, _l, _w in cap.REQUESTED}
