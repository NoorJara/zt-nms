"""The judgement of a silent node's transport segment (ADR-097). Synthetic topology."""

from datetime import UTC, datetime

from ztnms.modules.alerting import correlation as co

AT = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
EDGES = [
    co.Edge("agg", "acc1", ("a1",), ("u",)),
    co.Edge("acc1", "acc2", ("p1",), ("u",)),
    co.Edge("acc2", "acc3", ("p2",), ("u",)),
    co.Edge("agg", "hub", ("a2",), ("u",)),
    co.Edge("hub", "x", ("h1",), ("u",)),
    co.Edge("hub", "y", ("h2",), ("u",)),
]


def seen(text: str) -> co.Observation:
    return co.Observation(AT, "test", text)


def facts(silent: str, responding: str) -> dict[str, co.HostFact]:
    out = {h: co.HostFact(co.SILENT, 1, seen(h)) for h in silent.split()}
    out |= {h: co.HostFact(co.RESPONDING, 2, seen(h)) for h in responding.split()}
    return out


DOWN = co.PortFact(down=(seen("p1 down"),))


def test_segments_ordered_from_the_aggregator() -> None:
    segs = co.segments_of("acc3", EDGES, {"agg"})
    assert [(s.near, s.far) for s in segs] == [("agg", "acc1"), ("acc1", "acc2"), ("acc2", "acc3")]
    assert segs[1].members == ("acc2", "acc3")


def test_silent_group_with_observed_port_down_names_the_segment() -> None:
    got = co.judge("acc3", EDGES, {"agg"}, facts("acc2 acc3", "agg acc1"), {("acc1", "acc2"): DOWN})
    assert got.verdict == "probable_segment"
    assert got.segment is not None
    assert (got.segment.near, got.segment.far) == ("acc1", "acc2")


def test_silent_group_without_observation_is_only_a_dependency() -> None:
    got = co.judge("acc3", EDGES, {"agg"}, facts("acc2 acc3", "agg acc1"), {})
    assert got.verdict == "shared_dependency"
    assert "no hay una caída observada" in got.cause
    assert any("p1" in m for m in got.missing)


def test_a_port_down_does_not_count_while_something_behind_it_answers() -> None:
    got = co.judge("acc2", EDGES, {"agg"}, facts("acc2", "agg acc1 acc3"), {("acc1", "acc2"): DOWN})
    assert got.verdict == "uncertain"
    assert got.segment is None


def test_one_silent_node_among_answering_ones_stays_uncertain() -> None:
    up = co.PortFact(up=(seen("h1 up"),))
    got = co.judge("x", EDGES, {"agg"}, facts("x", "agg hub y"), {("hub", "x"): up})
    assert got.verdict == "uncertain"
    assert got.segment is None
    assert "y" in got.cause
    assert seen("h1 up") in got.con
    assert got.missing


def test_redundant_path_and_unmapped_node() -> None:
    ring = [co.Edge("agg", "a"), co.Edge("a", "b"), co.Edge("b", "agg")]
    assert co.judge("b", ring, {"agg"}, facts("b", "a"), {}).verdict == "redundant"
    assert co.judge("zz", ring, {"agg"}, {}, {}).verdict == "not_in_map"


def test_console_answer_of_the_far_end_changes_what_to_check() -> None:
    alive = {"acc2": seen("acc2 console")}
    got = co.judge(
        "acc3", EDGES, {"agg"}, facts("acc2 acc3", "agg acc1"), {("acc1", "acc2"): DOWN}, alive
    )
    assert alive["acc2"] in got.pro
    assert seen("acc1") in got.pro
    assert seen("acc1") not in got.con
    assert not any("alimentación" in c for c in got.checks_first)
