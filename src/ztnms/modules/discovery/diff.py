"""The difference between two discoveries of one node (M10, ADR-043), as the operator reads it:
interfaces new / missing / renumbered / renamed (same ifAlias, other ifName), optics inserted or
removed, new or removed VRFs and BGP peers. Pure functions over the lists ``store_result`` builds.
"""

from __future__ import annotations

from typing import Any

MAX_LIST = 50  # lists in the stored diff are cut (the counters stay exact)
GROUPS = {
    "interface": "interfaces",
    "optic": "optics",
    "vrf": "vrfs",
    "bgp_peer": "bgp_peers",
    "bgp_peer_af": "bgp_peers",
}
WORDS = {"interfaces": ("new", "gone"), "optics": ("inserted", "removed")}


def _split(ident: str) -> tuple[str, str]:
    kind, _, key = ident.partition(":")
    return kind, key


def build_diff(
    new: list[str],
    gone: list[str],
    renumbered: list[str],
    renamed: list[tuple[str, str]],
    *,
    activated: int = 0,
) -> dict[str, Any]:
    """Group the changes by what the operator cares about. ``renamed`` pairs (old key, new key)
    are reported once, as a rename, and not again as one missing plus one new interface."""
    moved_old = {old for old, _ in renamed}
    moved_new = {new_ for _, new_ in renamed}
    out: dict[str, dict[str, Any]] = {
        "interfaces": {"new": [], "gone": [], "renumbered": [], "renamed": []},
        "optics": {"inserted": [], "removed": []},
        "vrfs": {"new": [], "gone": []},
        "bgp_peers": {"new": [], "gone": []},
    }
    other = {"new": 0, "gone": 0}
    for idents, side in ((new, 0), (gone, 1)):
        for ident in idents:
            kind, key = _split(ident)
            group = GROUPS.get(kind)
            if group is None:
                other["gone" if side else "new"] += 1
                continue
            if kind == "interface" and key in (moved_old if side else moved_new):
                continue
            out[group][WORDS.get(group, ("new", "gone"))[side]].append(key)
    for ident in renumbered:
        kind, rest = _split(ident)
        if kind == "interface":
            out["interfaces"]["renumbered"].append(rest)
    out["interfaces"]["renamed"] = [f"{old} → {new_}" for old, new_ in renamed]
    counts = {f"{g}.{k}": len(v) for g, d in out.items() for k, v in d.items() if v}
    for g in out.values():
        for k, v in g.items():
            g[k] = v[:MAX_LIST]
    changed = bool(counts) or bool(other["new"] or other["gone"])
    return {
        **out,
        "other": other,
        "counts": counts,
        "activated": activated,
        "changed": changed,
    }


def describe(diff: dict[str, Any]) -> str:
    """One line for the event and the pipeline summary."""
    c = diff.get("counts", {})
    labels = {
        "interfaces.new": "interfaces nuevas",
        "interfaces.gone": "interfaces ausentes",
        "interfaces.renumbered": "interfaces renumeradas",
        "interfaces.renamed": "interfaces renombradas",
        "optics.inserted": "ópticas insertadas",
        "optics.removed": "ópticas retiradas",
        "vrfs.new": "VRF nuevas",
        "vrfs.gone": "VRF ausentes",
        "bgp_peers.new": "peers BGP nuevos",
        "bgp_peers.gone": "peers BGP ausentes",
    }
    parts = [f"{n} {labels[k]}" for k, n in c.items() if k in labels]
    other = diff.get("other", {})
    if other.get("new") or other.get("gone"):
        parts.append(f"otros +{other.get('new', 0)}/-{other.get('gone', 0)}")
    if diff.get("activated"):
        parts.append(f"{diff['activated']} ítems activados por política")
    return ", ".join(parts)
