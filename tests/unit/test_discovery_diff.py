"""M10 / 10.4: the diff between two discoveries, grouped as the operator reads it."""

from ztnms.modules.discovery.diff import build_diff, describe
from ztnms.modules.discovery.store import _renamed


class Row:
    def __init__(self, kind: str, key: str, alias: str = "") -> None:
        self.kind, self.key, self.attrs = kind, key, {"alias": alias}


def test_groups_interfaces_optics_vrfs_and_bgp_peers() -> None:
    diff = build_diff(
        new=[
            "interface:Gi0/1", "optic:Gi0/1 SFP", "vrf:CLIENTE-A", "bgp_peer:10.0.0.9",
            "ospf_area:0.0.0.1",
        ],
        gone=[
            "interface:Gi0/9", "optic:Gi0/9 SFP", "vrf:OLD", "bgp_peer_af:10.0.0.2",
            "entity:fan",
        ],
        renumbered=["interface:Gi0/2 (2 → 7)"],
        renamed=[],
        activated=3,
    )  # fmt: skip
    assert diff["changed"]
    assert diff["interfaces"] == {
        "new": ["Gi0/1"], "gone": ["Gi0/9"], "renumbered": ["Gi0/2 (2 → 7)"], "renamed": [],
    }  # fmt: skip
    assert diff["optics"] == {"inserted": ["Gi0/1 SFP"], "removed": ["Gi0/9 SFP"]}
    assert diff["vrfs"] == {"new": ["CLIENTE-A"], "gone": ["OLD"]}
    assert diff["bgp_peers"] == {"new": ["10.0.0.9"], "gone": ["10.0.0.2"]}
    assert diff["other"] == {"new": 1, "gone": 1}
    assert diff["activated"] == 3
    text = describe(diff)
    assert "interfaces nuevas" in text
    assert "ópticas retiradas" in text
    assert "3 ítems activados por política" in text


def test_no_changes_is_not_a_change() -> None:
    diff = build_diff([], [], [], [])
    assert not diff["changed"]
    assert describe(diff) == ""


def test_a_renamed_port_is_reported_once() -> None:
    gone = [Row("interface", "Gi0/1", "ENLACE-A"), Row("interface", "Gi0/5", "")]
    current = {("interface", "Ten0/1"): Row("interface", "Ten0/1", "ENLACE-A")}
    pairs = _renamed(gone, ["interface:Ten0/1"], current)  # type: ignore[arg-type]
    assert pairs == [("Gi0/1", "Ten0/1")]
    diff = build_diff(["interface:Ten0/1"], ["interface:Gi0/1", "interface:Gi0/5"], [], pairs)
    assert diff["interfaces"]["renamed"] == ["Gi0/1 → Ten0/1"]
    assert diff["interfaces"]["new"] == []  # not listed again as new
    assert diff["interfaces"]["gone"] == ["Gi0/5"]  # the one without an alias is just gone


def test_an_empty_alias_never_matches() -> None:
    gone = [Row("interface", "Gi0/1", "")]
    current = {("interface", "Gi0/2"): Row("interface", "Gi0/2", "")}
    assert _renamed(gone, ["interface:Gi0/2"], current) == []  # type: ignore[arg-type]


def test_lists_are_cut_but_the_counters_stay_exact() -> None:
    new = [f"interface:Gi0/{i}" for i in range(80)]
    diff = build_diff(new, [], [], [])
    assert len(diff["interfaces"]["new"]) == 50
    assert diff["counts"]["interfaces.new"] == 80
