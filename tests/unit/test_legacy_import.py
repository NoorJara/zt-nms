import json
from pathlib import Path

import pytest

from ztnms.modules.discovery.legacy_import import inventory_csv, parse

FIXTURES = Path(__file__).parents[2] / "lab/import"


def test_zabbix_literal_oid_and_selected_threshold() -> None:
    rows, _ = parse("zabbix", json.loads((FIXTURES / "zabbix-m14.json").read_text()))
    a, b = rows
    assert a.ip == "198.18.210.1"
    assert a.items[0].oid == "1.3.6.1.2.1.1.3.0"
    assert a.items[0].interval_s == 60
    assert a.items[0].thresholds == ["< 10"]
    assert a.items[0].unsupported_thresholds == 1
    assert b.status == "rejected"
    assert inventory_csv(rows, "M14").splitlines() == [
        "ip_gestion,nodo,sitio",
        "198.18.210.1,Zabbix A,M14",
    ]


def test_prtg_joins_by_parentid_never_by_name_and_detects_ip_conflict() -> None:
    fixture = json.loads((FIXTURES / "prtg-m14.json").read_text())
    fixture["sensors"].append({"objid": 4, "device": "PRTG B"})
    rows, messages = parse("prtg", fixture)
    assert [len(r.items) for r in rows] == [1, 1]
    assert rows[0].items[0].oid is None
    assert rows[1].items[0].interval_s == 30
    assert "1 sensores" in messages[0]
    fixture["devices"][0]["host"] = fixture["devices"][1]["host"]
    rows, _ = parse("prtg", fixture)
    assert [r.status for r in rows] == ["conflict", "conflict"]


def test_bounded_schema_errors() -> None:
    with pytest.raises(ValueError, match="zabbix_export"):
        parse("zabbix", {"devices": []})
    with pytest.raises(ValueError, match="hasta 500"):
        parse("prtg", {"devices": [{}] * 501})
