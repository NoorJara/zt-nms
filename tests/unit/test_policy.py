"""Policies: schema (no OIDs/metrics, ADR-024), form parsing and field-by-field inheritance."""

import pytest

from ztnms.core import policy as pol


def test_schema_rejects_unknown_fields_like_oid_lists() -> None:
    with pytest.raises(pol.PolicyError):
        pol.parse_settings({"oids": ["1.3.6.1.2.1.2.2.1.10"]})
    with pytest.raises(pol.PolicyError):
        pol.parse_settings({"metrics": ["ifHCInOctets"]})


def test_schema_bounds() -> None:
    with pytest.raises(pol.PolicyError):
        pol.parse_settings({"interval_optics_s": 5})
    with pytest.raises(pol.PolicyError):
        pol.parse_settings({"cli_method": "rlogin"})
    ok = pol.parse_settings({"catalog_mode": "auto", "discover_mpls": False})
    assert ok.explicit() == {"catalog_mode": "auto", "discover_mpls": False}


def test_form_parsing_inherit_and_types() -> None:
    form = {
        "discover_optics": "off",
        "discover_mpls": "inherit",
        "discovery_max_pdus": "300",
        "snmp_timeout_s": "2,5",
        "catalog_mode": "",
        "csrf_token": "x",
    }
    assert pol.form_to_settings(form) == {
        "discover_optics": False,
        "discovery_max_pdus": 300,
        "snmp_timeout_s": 2.5,
    }


def test_every_field_has_a_label() -> None:
    assert set(pol.FIELD_LABELS) == set(pol.PolicySettings.model_fields)
    assert set(pol.BUILTIN) <= set(pol.PolicySettings.model_fields)


def test_effective_policy_helpers() -> None:
    eff = pol.EffectivePolicy(
        {
            "discover_optics": pol.Valued(False, "site"),
            "interval_optics_s": pol.Valued(600, "role"),
            "catalog_mode": pol.Valued("auto", "node"),
            "discovery_parallel": pol.Valued(2, "site"),
        }
    )
    assert not eff.part_enabled(pol.Category.OPTICS)
    assert eff.interval_for("optics") == 600
    assert eff.catalog_mode is pol.CatalogMode.AUTO
    assert eff.parallel_key() == "site"
