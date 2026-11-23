from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from lab.traps.loopgen import PREFIX, packet

from ztnms.modules.alerting import loop_signals as loop
from ztnms.modules.alerting import traps

FIXTURE = Path(__file__).parents[2] / "lab/traps/loop_profiles.json"


@pytest.mark.parametrize(
    ("kind", "state"),
    [
        ("guard", "isolated"),
        ("storm", "isolated"),
        ("stp", "isolated"),
        ("mac_flap", "isolated"),
        ("recovery", "isolated"),
        ("unknown", None),
    ],
)
def test_normalization_requires_exact_profile(kind: str, state: str | None) -> None:
    wire = traps.decode(packet(kind, "fixture"))
    signal = loop.normalize(wire, loop.profiles(json.loads(FIXTURE.read_text())))
    assert (signal and signal["state"]) == state
    if kind == "mac_flap":
        assert signal is not None
        assert signal["ports"] == [3, 4]
        assert signal["mac"] == "02:00:00:00:00:01"
        assert signal["vlan"] == 42
        assert loop.normalize(wire, {}) is None


def test_partial_fields_and_reserved_oids_are_conservative() -> None:
    wire = traps.decode(packet("mac_flap", "fixture", mac=None))
    signal = loop.normalize(wire, loop.profiles(json.loads(FIXTURE.read_text())))
    assert signal
    assert signal["state"] == "insufficient"
    with pytest.raises(ValueError, match="reservado"):
        loop.profiles({loop.STP_CHANGE: {"kind": "guard", "port": f"{PREFIX}.1.1.0"}})


def evidence(id_: int, kind: str, node: int, port: int, vlan: int | None = 42) -> dict[str, Any]:
    return {
        "id": id_,
        "kind": kind,
        "node": node,
        "ports": [port],
        "vlan": vlan,
        "partial": False,
        "mac": None,
    }


def test_independent_families_same_port_or_observed_link() -> None:
    guard = evidence(1, "guard", 1, 10)
    storm = evidence(2, "storm", 2, 11)
    assert loop.classify([guard, storm], set())[0] == "isolated"
    assert loop.classify([guard, storm], {(1, 10, 2, 11)})[0] == "confirmed"
    assert loop.classify([guard, {**storm, "node": 1, "ports": [10]}], set())[2] == [1, 2]
    assert loop.classify([guard, {**storm, "vlan": 43}], {(1, 10, 2, 11)})[0] == "isolated"
    assert loop.classify([guard, {**storm, "kind": "guard"}], {(1, 10, 2, 11)})[0] == "isolated"


def test_stp_and_rapid_interface_changes_produce_suspicion() -> None:
    a = evidence(1, "stp", 1, 10, None)
    b = evidence(2, "stp", 2, 11, None)
    assert loop.classify([a, b], set())[0] == "suspected"
    links = [
        evidence(i, kind, 1, 10, None)
        for i, kind in enumerate(("interface_down", "interface_up", "interface_down"), 3)
    ]
    assert loop.classify(links, set())[0] == "suspected"
    assert loop.classify(links[:-1], set())[0] == "isolated"
