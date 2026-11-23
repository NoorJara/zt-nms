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
