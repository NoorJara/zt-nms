"""The pure matching, grouping and threshold logic of the operator's trap rules."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from ztnms.modules.alerting import trap_rules as logic

BASE = "1.3.6.1.4.1.99999.7"  # SYNTHETIC enterprise OIDs: not any vendor's
VLAN, MAC, VALUE = f"{BASE}.1", f"{BASE}.2", f"{BASE}.3"
T0 = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


def rule(**definition: object) -> logic.Rule:
    base: dict[str, object] = {
        "group_by": [{"oid": VLAN, "kind": "number", "label": "VLAN"},
                     {"oid": MAC, "kind": "mac", "label": "MAC"}],
        "mode": "count", "count": 3, "window_s": 300,
    }  # fmt: skip
    return logic.Rule(
        1, "MAC flapping", "MAC flapping", "warning", f"{BASE}.0.1",
        logic.Definition.model_validate({**base, **definition}),
    )  # fmt: skip


def event(
    n: int, *, at: float = 0, node: int = 10, vlan: int | None = 100, mac: str = "0011223344aa",
    oid: str = f"{BASE}.0.1", value: int = 5,
) -> logic.Event:  # fmt: skip
    varbinds = [
        {"oid": MAC, "type": "OctetString", "value": "?", "hex": mac},
        {"oid": VALUE, "type": "Gauge32", "value": str(value)},
    ]
    if vlan is not None:
        varbinds.append({"oid": f"{VLAN}.7", "type": "Integer32", "value": str(vlan)})
    return logic.Event(n, T0 + timedelta(seconds=at), node, 1, oid, varbinds, f"equipo {node}")


def test_two_stay_below_the_third_opens_the_fourth_repeats_and_groups_stay_apart() -> None:
    two = logic.simulate(rule(), [event(1), event(2, at=60)])
    assert (two.matched, two.alarms) == (2, 0)
    assert "no alcanzan el umbral" in two.verdict
    four = logic.simulate(
        rule(), [event(i, at=i * 30) for i in range(1, 5)]
        + [event(9, node=11), event(10, vlan=200), event(11, mac="0011223344bb")]
    )  # fmt: skip
    assert four.alarms == 1
    assert len(four.groups) == 4  # other equipment, VLAN or MAC never mix
    main = max(four.groups.values(), key=lambda g: g.matches)
    assert (main.matches, main.best_in_window, main.alarms) == (4, 3, 1)


def test_the_window_counts_only_recent_receptions() -> None:
    spread = logic.simulate(rule(), [event(1), event(2, at=200), event(3, at=400)])
    assert spread.alarms == 0
    assert max(g.best_in_window for g in spread.groups.values()) == 2


def test_missing_fields_do_not_count_and_are_named() -> None:
    result = logic.simulate(rule(), [event(1, vlan=None), event(2, vlan=None)])
    assert (result.matched, result.alarms) == (0, 0)
    assert result.incomplete[0][1] == ("VLAN",)
    assert "faltan campos" in result.verdict
    nothing = logic.simulate(rule(), [event(1, oid=f"{BASE}.0.9")])
    assert nothing.verdict == "Ningún trap guardado coincide con la regla."


def test_numeric_threshold_and_typed_operators() -> None:
    high = rule(mode="value", threshold={"oid": VALUE, "op": "gt", "value": 10}, group_by=[])
    low = logic.simulate(high, [event(1, value=10)])
    assert (low.alarms, low.below) == (0, 1)
    assert "ningún valor cruza" in low.verdict
    assert logic.simulate(high, [event(1, value=11)]).alarms == 1
    cond = logic.Condition(oid=VLAN, kind="number", op="ge", value="100")
    assert logic.holds(cond, event(1).varbinds)
    assert not logic.holds(logic.Condition(oid=MAC, kind="mac", op="eq", value="00:11:22:33:44:bb"),
                           event(1).varbinds)  # fmt: skip
    for bad in (
        {"oid": MAC, "kind": "mac", "op": "gt", "value": "1"},
        {"oid": VLAN, "kind": "number", "op": "contains", "value": "1"},
        {"oid": VLAN, "kind": "number", "op": "gt", "value": "muchos"},
        {"oid": "ifIndex", "kind": "number", "op": "gt", "value": "1"},
        {"oid": MAC, "kind": "mac", "op": "eq", "value": "zz"},
    ):
        with pytest.raises(ValidationError):
            logic.Condition.model_validate(bad)


def test_recovery_closes_the_same_incident_only() -> None:
    r = rule(recovery_oid=f"{BASE}.0.2")
    run = [event(1), event(2, at=10), event(3, at=20),
           event(4, at=30, oid=f"{BASE}.0.2", vlan=200),  # another incident
           event(5, at=40, oid=f"{BASE}.0.2"), event(6, at=50), event(7, at=60),
           event(8, at=70)]  # fmt: skip
    result = logic.simulate(r, run)
    assert (result.alarms, result.recovered) == (2, 1)


def test_the_rule_is_explained_in_plain_words() -> None:
    text = " ".join(logic.describe(rule()))
    assert "3 veces en 5 min" in text
    assert "equipo + VLAN + MAC" in text
    assert "el silencio no demuestra" in text


def test_the_rule_explanation_is_fully_english_in_english() -> None:
    from ztnms import i18n

    token = i18n.set_language("en")
    try:
        text = " ".join(logic.describe(rule(recovery_oid=f"{BASE}.0.2")))
    finally:
        i18n.reset_language(token)
    assert "it arrives 3 times in 5 min" in text
    assert "device + VLAN + MAC" in text
    assert "It closes on its own when trap" in text
    for spanish in ("lleguen", "equipo", "se cierra", "alarma", "cuando", "desde"):
        assert spanish not in text.lower(), spanish


def test_a6_03_a_trap_that_opens_and_recovers_is_refused_and_never_simulated_as_opening() -> None:
    same = rule(mode="once", recovery_oid=f"{BASE}.0.1")
    assert logic.overlap_problem(same.trap_oid, same.definition) is not None
    # a different recovery OID, or provably different values of the same field, are fine
    other = rule(mode="once", recovery_oid=f"{BASE}.0.2")
    assert logic.overlap_problem(other.trap_oid, other.definition) is None
    up = {"oid": VALUE, "kind": "number", "op": "eq", "value": "1"}
    down = {"oid": VALUE, "kind": "number", "op": "eq", "value": "0"}
    split = rule(
        mode="once", recovery_oid=f"{BASE}.0.1", conditions=[up], recovery_conditions=[down]
    )
    assert logic.overlap_problem(split.trap_oid, split.definition) is None
    wide = rule(
        mode="once", recovery_oid=f"{BASE}.0.1",
        conditions=[{"oid": VALUE, "kind": "number", "op": "gt", "value": "0"}],
        recovery_conditions=[down],
    )  # fmt: skip
    assert logic.overlap_problem(wide.trap_oid, wide.definition) is not None
    # an existing overlapping rule: like the receiver, the simulation promises no alarm
    result = logic.simulate(same, [event(1), event(2, at=30)])
    assert result.alarms == 0
