"""The judgement of a silent node's transport segment (ADR-097). Synthetic topology."""

from datetime import UTC, datetime, timedelta

from ztnms.core.models import Node
from ztnms.modules.alerting import correlation as co
from ztnms.modules.alerting.correlation_gather import host_fact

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


def _at(minutes: int, text: str) -> co.Observation:
    return co.Observation(AT + timedelta(minutes=minutes), "test", text)


SILENT_BEHIND = "acc2 acc3"
KEY = ("acc1", "acc2")


def _judge(hosts: dict[str, co.HostFact], port: co.PortFact, **more: bool) -> co.Judgement:
    return co.judge("acc3", EDGES, {"agg"}, hosts, {KEY: port}, **more)


def test_f01_a_port_that_recovered_no_longer_names_the_segment() -> None:
    events = [("p1", "down", _at(1, "fell")), ("p1", "up", _at(3, "back"))]
    port = co.port_fact(("p1",), events)
    got = _judge(facts(SILENT_BEHIND, "agg acc1"), port)
    assert not port.down
    assert got.verdict != "probable_segment"
    assert any("se recuperó" in b for b in got.blockers)
    assert "back" in {o.text for o in got.con}
    # and a fall after the recovery counts again
    again = co.port_fact(("p1",), [*events, ("p1", "down", _at(5, "fell again"))])
    assert _judge(facts(SILENT_BEHIND, "agg acc1"), again).verdict == "probable_segment"


def test_f02_old_or_rebooted_state_is_not_silence() -> None:
    now = AT + timedelta(minutes=30)
    grace = timedelta(seconds=120)

    def fact(**kw: object) -> str:
        values: dict[str, object] = {
            "mon_status": "warning",
            "mon_fail_count": 3,
            "mon_status_at": now,
            "mon_last_ok_at": AT,
            "mon_detail": None,
        }
        node = Node(**(values | kw))
        return host_fact("n", node, None, now, grace, AT).state

    assert fact() == co.SILENT
    assert fact(mon_status_at=AT) == co.UNKNOWN  # an old check says nothing
    assert (
        fact(mon_fail_count=0, mon_last_ok_at=now, mon_detail="reinicio reciente") == co.RESPONDING
    )
    assert (
        fact(mon_fail_count=0, mon_last_ok_at=AT, mon_detail="acceso SNMP rechazado") == co.UNKNOWN
    )
    assert fact(mon_status="up", mon_fail_count=1, mon_last_ok_at=now) == co.UNKNOWN


def test_f03_a_device_nobody_can_speak_for_keeps_the_cause_open() -> None:
    for unheard in (co.HostFact(), co.HostFact(co.UNKNOWN, 5)):  # not monitored | no recent check
        hosts = facts("acc3", "agg acc1") | {"acc2": unheard}
        got = _judge(hosts, DOWN)
        assert got.verdict != "probable_segment"
        assert any("No se sabe" in b and "acc2" in b for b in got.blockers)
    got = _judge(facts(SILENT_BEHIND, "agg"), DOWN)  # the previous neighbour unheard
    assert got.verdict != "probable_segment"
    assert any("vecino anterior acc1" in b for b in got.blockers)


def test_f04_a_parallel_link_not_known_down_keeps_the_cause_open() -> None:
    edges = [*EDGES, co.Edge("acc1", "acc2", ("p9",), ("u",))]
    fell = ("p1", "down", _at(1, "p1 down"))
    for events in ([fell, ("p9", "up", _at(1, "p9 up"))], [fell]):
        port = co.port_fact(("p1", "p9"), events)
        got = co.judge("acc3", edges, {"agg"}, facts(SILENT_BEHIND, "agg acc1"), {KEY: port})
        assert got.verdict != "probable_segment"
        assert any("p9" in b for b in got.blockers)
    both = co.port_fact(("p1", "p9"), [fell, ("p9", "down", _at(1, "p9 down"))])
    got = co.judge("acc3", edges, {"agg"}, facts(SILENT_BEHIND, "agg acc1"), {KEY: both})
    assert got.verdict == "probable_segment"
    unnamed = [*EDGES, co.Edge("acc1", "acc2")]
    got = co.judge("acc3", unnamed, {"agg"}, facts(SILENT_BEHIND, "agg acc1"), {KEY: DOWN})
    assert got.verdict != "probable_segment"
    assert any("sin puerto" in b for b in got.blockers)


def test_f05_a_truncated_map_never_names_a_segment() -> None:
    got = _judge(facts(SILENT_BEHIND, "agg acc1"), DOWN, truncated=True)
    assert got.verdict == "uncertain"
    assert got.segment is None
    assert any("recortado" in b for b in got.blockers)


def test_the_positive_case_says_what_allows_it() -> None:
    got = _judge(facts(SILENT_BEHIND, "agg acc1"), DOWN)
    assert got.verdict == "probable_segment"
    assert len(got.basis) == 4
    assert not got.blockers


def test_f09_a_newer_unknown_or_not_present_does_not_leave_the_old_down_in_force() -> None:
    for reading in ("notPresent", "unknown", "testing"):
        events = [("p1", "down", _at(1, "fell")), ("p1", reading, _at(3, f"now {reading}"))]
        port = co.port_fact(("p1",), events)
        got = _judge(facts(SILENT_BEHIND, "agg acc1"), port)
        assert not port.down
        assert got.verdict != "probable_segment"
        assert [o.text for o in got.other] == [f"now {reading}"]
        assert any(f"«{reading}»" in b and "no acredita" in b for b in got.blockers)


def test_two_falls_with_a_recovery_between_are_two_episodes() -> None:
    def on(minutes: int, text: str) -> co.Observation:
        return co.Observation(AT + timedelta(minutes=minutes), "test", text, "acc1 · p1")

    port = co.port_fact(
        ("p1",),
        [
            ("p1", "down", on(1, "first fall")),
            ("p1", "up", on(3, "back")),
            ("p1", "down", on(5, "second fall")),
            ("p1", "down", on(6, "still down")),
        ],
    )
    assert [o.text for o in port.down] == ["second fall", "still down"]
    assert [o.text for o in port.earlier] == ["first fall", "back"]
    first, second = port.earlier[0].incident, port.down[0].incident
    assert first != second
    assert {o.incident for o in port.earlier} == {first}
    assert {o.incident for o in port.down} == {second}
    got = _judge(facts(SILENT_BEHIND, "agg acc1"), port)
    assert got.verdict == "probable_segment"
    assert not {"first fall", "back"} & {o.text for o in got.pro}
    assert "still down" in got.basis[3]


def test_f02_the_node_itself_answering_again_leaves_nothing_to_locate() -> None:
    got = _judge(facts("acc2", "agg acc1 acc3"), DOWN)
    assert got.verdict == "uncertain"
    assert got.segment is None
    assert "no hay una falla vigente" in got.headline
    stale = facts("acc2", "agg acc1") | {"acc3": co.HostFact(co.UNKNOWN, 3)}
    got = _judge(stale, DOWN)
    assert got.verdict != "probable_segment"
    assert any("No se sabe" in b and "acc3" in b for b in got.blockers)


def test_f04_one_relation_standing_for_two_lines_needs_both_ports() -> None:
    rest = [e for e in EDGES if (e.a, e.b) != KEY]
    one_port = [*rest, co.Edge("acc1", "acc2", ("p1",), ("u",), lines=2)]
    got = co.judge("acc3", one_port, {"agg"}, facts(SILENT_BEHIND, "agg acc1"), {KEY: DOWN})
    assert got.verdict != "probable_segment"
    assert any("2 enlace(s)" in b and "sin puerto" in b for b in got.blockers)
    two = [*rest, co.Edge("acc1", "acc2", ("p1", "p9"), ("u", "v"), lines=2)]
    both = co.port_fact(("p1", "p9"), [("p1", "down", _at(1, "a")), ("p9", "down", _at(1, "b"))])
    got = co.judge("acc3", two, {"agg"}, facts(SILENT_BEHIND, "agg acc1"), {KEY: both})
    assert got.verdict == "probable_segment"
