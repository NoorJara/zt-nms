"""D3: impact of a node going down, on synthetic graphs (no database)."""

from ztnms.core.impact import analyze


def adj(*links: tuple[int, int]) -> dict[int, set[int]]:
    out: dict[int, set[int]] = {}
    for a, b in links:
        out.setdefault(a, set()).add(b)
        out.setdefault(b, set()).add(a)
    return out


def test_chain_isolates_what_hangs_behind_the_failed_node() -> None:
    g = adj((1, 2), (2, 3), (3, 4))  # PE 1 - 2 - 3 - 4
    r = analyze(g, 2, {1}, all_nodes={1, 2, 3, 4})
    assert (r.anchor_kind, r.isolated) == ("pe", [3, 4])
    assert r.degraded == [1]  # the PE loses a neighbour but is the reference itself


def test_ring_keeps_a_backup_path() -> None:
    g = adj((1, 2), (2, 3), (3, 4), (4, 1))  # ring with PE 1
    r = analyze(g, 2, {1}, all_nodes={1, 2, 3, 4})
    assert r.isolated == []
    assert 3 in r.degraded  # lost the neighbour 2, still has 4


def test_failed_pe_cuts_its_dependents_unless_another_pe_reaches_them() -> None:
    g = adj((1, 2), (2, 3), (3, 4))  # PEs 1 and 4, node 2 hangs from 1, 3 from 4
    r = analyze(g, 1, {1, 4}, all_nodes={1, 2, 3, 4})
    assert r.failed_is_anchor
    assert r.isolated == []  # 2 still reaches PE 4 through 3
    star = adj((1, 2), (1, 3))
    r2 = analyze(star, 1, {1}, all_nodes={1, 2, 3})
    assert (r2.anchor_kind, r2.isolated) == ("none", [])  # no reference left: nothing is judged


def test_without_pe_the_largest_group_is_the_reference() -> None:
    g = adj((1, 2), (2, 3), (3, 4), (4, 5))
    r = analyze(g, 4, set(), all_nodes={1, 2, 3, 4, 5})
    assert r.anchor_kind == "largest"
    assert r.isolated == [5]  # the small side is the one cut off


def test_unlinked_nodes_are_counted_not_judged() -> None:
    g = adj((1, 2), (2, 3))
    r = analyze(g, 2, {1}, all_nodes={1, 2, 3, 9, 10})
    assert r.unlinked == 2
    assert r.isolated == [3]
    assert not analyze(g, 9, {1}, all_nodes={1, 2, 3, 9}).node_has_links


def test_nodes_already_cut_off_before_are_not_blamed_on_this_one() -> None:
    g = adj((1, 2), (5, 6))  # 5-6 is another island with no PE
    r = analyze(g, 2, {1}, all_nodes={1, 2, 5, 6})
    assert r.isolated == []
    assert r.no_path_before == 2
