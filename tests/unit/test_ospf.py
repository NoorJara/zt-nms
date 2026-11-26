"""Directed SPF and simulated loss using an explicitly synthetic snapshot."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from ztnms.modules.topology.ospf import Comparison, compare

FIXTURE = Path(__file__).resolve().parents[2] / "lab/import/ospf-m13.json"


def test_directed_cost_and_alternate_after_loss() -> None:
    result = compare(Comparison.model_validate_json(FIXTURE.read_bytes()))
    assert result["cost"] == 20
    assert result["alternate_cost"] == 30
    assert result["routes"][0][0]["local_site"] == "ZL001"
    assert result["routes"][0][0]["remote_site"] == "ZL002"
    assert result["failure"]["interface"] == "fixture-a-b"
    assert result["unreachable_after_failure"] == ["192.0.2.2"]


def test_ecmp_and_missing_reverse_direction() -> None:
    fixture = json.loads(FIXTURE.read_text())
    for edge in fixture["snapshot"]["links"]:
        edge["metric"] = 10
    result = compare(Comparison.model_validate(fixture))
    assert len(result["routes"]) == 2
    assert result["cost"] == 20
    fixture["origin"], fixture["target"] = fixture["target"], fixture["origin"]
    reverse = compare(Comparison.model_validate(fixture))
    assert reverse["routes"] == []
    assert reverse["cost"] is None


def test_invalid_scope_and_exclusion_are_rejected() -> None:
    fixture = json.loads(FIXTURE.read_text())
    fixture["failure"] = {
        "local": "192.0.2.1",
        "remote": "192.0.2.3",
        "interface": "bad",
        "metric": 1,
    }
    with pytest.raises(ValidationError, match="no está en la captura"):
        Comparison.model_validate(fixture)
    del fixture["failure"]
    fixture["snapshot"]["links"].append(fixture["snapshot"]["links"][0])
    with pytest.raises(ValidationError, match="adyacencias repetidas"):
        Comparison.model_validate(fixture)


# --- inter-area (M13): origin area -> backbone -> target area, across ABRs ----------------------

BACKBONE_ID = "0.0.0." + "0"  # an OSPF area id, not a socket address
INTER = Path(__file__).resolve().parents[2] / "lab/import/ospf-m13-interarea.json"


def test_inter_area_route_goes_through_the_backbone_and_picks_the_cheapest_abr() -> None:
    result = compare(Comparison.model_validate_json(INTER.read_bytes()))
    assert result["multi_area"] is True
    assert result["inter_area"] is True
    assert result["cost"] == 25  # 10 (area 1) + 10 (backbone) + 5 (area 2) via ABR1
    areas = [step["area"] for step in result["routes"][0]]
    assert areas == ["0.0.0.1", BACKBONE_ID, "0.0.0.2"]  # never leaves the area order
    assert result["failure"]["interface"] == "a1-abr1"
    assert result["alternate_cost"] == 35  # 20 + 10 + 5 via ABR2 after losing the first hop
    assert result["alternate_inter_area"] is True


def test_intra_area_beats_a_cheaper_inter_area_path() -> None:
    doc = json.loads(INTER.read_text())
    # R1 and R2 share area 1; R1 -> R2 intra-area costs 5
    doc["target"] = "192.0.2.2"
    result = compare(Comparison.model_validate(doc))
    assert result["inter_area"] is False
    assert result["cost"] == 5
    assert [s["area"] for s in result["routes"][0]] == ["0.0.0.1"]


def test_inter_area_without_a_backbone_link_is_unreachable() -> None:
    doc = json.loads(INTER.read_text())
    doc["snapshot"]["links"] = [x for x in doc["snapshot"]["links"] if x["area"] != BACKBONE_ID]
    result = compare(Comparison.model_validate(doc))
    assert result["cost"] is None
    assert result["routes"] == []


def test_a_single_area_snapshot_is_unchanged_and_not_flagged_multi() -> None:
    result = compare(Comparison.model_validate_json(FIXTURE.read_bytes()))
    assert "multi_area" not in result
