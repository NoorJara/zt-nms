"""The rule engine: hysteresis, minimum duration, escalation, states, silence."""

import pytest
from pydantic import ValidationError

from ztnms.core.alert_rules import Current, Rule, RuleSpec, decide

HEALTHY = frozenset({"up"})


def rule(**kw: object) -> Rule:
    base = {
        "key": "default:cpu", "metric": "cpu.usage", "op": "gt", "trigger": 85.0, "recover": 75.0,
        "for_s": 0, "severity": "warning", "title": "CPU alta", "source": "default",
    }  # fmt: skip
    return Rule(**{**base, **kw})  # type: ignore[arg-type]


def test_opens_above_the_trigger_and_not_between_recover_and_trigger() -> None:
    r = [rule()]
    assert decide(r, 90, None, None, None, None, 0).action == "open"
    assert decide(r, 80, None, None, None, None, 0).action == "none"  # between 75 and 85: not open


def test_hysteresis_keeps_the_alert_open_until_the_recovery_threshold() -> None:
    r = [rule()]
    cur = Current("warning")
    assert decide(r, 80, None, None, cur, None, 0).action == "none"  # still above 75: stays
    assert decide(r, 76, None, None, cur, None, 0).action == "none"
    assert decide(r, 75, None, None, cur, None, 0).action == "resolve"  # at the recovery limit
    assert decide(r, 50, None, None, cur, None, 0).action == "resolve"


def test_a_value_hovering_around_the_limit_opens_exactly_once() -> None:
    r = [rule()]
    current: Current | None = None
    opened = resolved = 0
    for v in (90, 84, 86, 80, 88, 82, 84, 87, 70, 90, 60):
        d = decide(r, v, None, None, current, None, 0)
        if d.action == "open":
            opened += 1
            current = Current("warning")
        elif d.action == "resolve":
            resolved += 1
            current = None
    assert (opened, resolved) == (2, 2)  # 90..87 is one episode, 90 after 70 another; no flapping


def test_minimum_duration_before_opening_and_timer_reset() -> None:
    r = [rule(for_s=300)]
    d = decide(r, 90, None, None, None, None, 1000)
    assert (d.action, d.pending_since) == ("pending", 1000)
    d = decide(r, 91, None, None, None, 1000, 1200)
    assert d.action == "pending"  # 200 s: not yet
    assert decide(r, 91, None, None, None, 1000, 1300).action == "open"  # 300 s
    # the value dropped before the time elapsed: the timer starts again next time
    assert decide(r, 70, None, None, None, 1000, 1250).pending_since is None


def test_escalation_and_de_escalation_with_two_rules() -> None:
    warn = rule(key="d:w", trigger=85.0, recover=75.0, severity="warning")
    crit = rule(key="d:c", trigger=95.0, recover=90.0, severity="critical")
    rs = [warn, crit]
    assert decide(rs, 90, None, None, None, None, 0).severity == "warning"
    assert decide(rs, 97, None, None, None, None, 0).severity == "critical"
    d = decide(rs, 97, None, None, Current("warning"), None, 0)
    assert (d.action, d.severity) == ("change", "critical")  # escalates
    d = decide(rs, 92, None, None, Current("critical"), None, 0)
    assert d.action == "none"  # above 90: the critical breach still holds
    d = decide(rs, 88, None, None, Current("critical"), None, 0)
    assert (d.action, d.severity) == ("change", "warning")  # below 90: only warning remains
    assert decide(rs, 70, None, None, Current("critical"), None, 0).action == "resolve"


def test_lower_than_rule_for_optical_power() -> None:
    low = rule(key="d:rx", metric="optic.rx_power", op="lt", trigger=-25.0, recover=-23.0,
               severity="critical")  # fmt: skip
    assert decide([low], -26, None, None, None, None, 0).action == "open"
    assert decide([low], -24, None, None, None, None, 0).action == "none"
    assert decide([low], -24, None, None, Current("critical"), None, 0).action == "none"
    assert decide([low], -22.5, None, None, Current("critical"), None, 0).action == "resolve"


def test_state_rule_opens_on_unhealthy_and_resolves_on_healthy() -> None:
    down = rule(key="d:if", metric="if.oper_status", op="not_healthy", trigger=None, recover=None,
                severity="critical")  # fmt: skip
    assert decide([down], 2.0, "down", HEALTHY, None, None, 0).action == "open"
    assert decide([down], 1.0, "up", HEALTHY, None, None, 0).action == "none"
    assert decide([down], 2.0, "down", HEALTHY, Current("critical"), None, 0).action == "none"
    assert decide([down], 1.0, "up", HEALTHY, Current("critical"), None, 0).action == "resolve"


def test_silence_never_opens_or_resolves() -> None:
    r = [rule()]
    assert decide(r, None, None, None, None, None, 0).action == "none"
    assert decide(r, None, None, None, Current("warning"), None, 0).action == "none"


def test_spec_validation_rejects_incoherent_rules() -> None:
    ok = RuleSpec(
        id="cpu-high", metric="cpu.usage", op="gt", trigger=85, recover=75, severity="warning"
    )
    assert Rule.from_spec(ok, source="default", prefix="default").recover == 75
    no_hyst = RuleSpec(id="x1", metric="cpu.usage", op="gt", trigger=85, severity="info")
    assert Rule.from_spec(no_hyst, source="default", prefix="d").recover == 85
    for bad in (
        {"id": "a1", "metric": "cpu.usage", "op": "gt", "severity": "info"},  # no trigger
        {
            "id": "a1",
            "metric": "cpu.usage",
            "op": "gt",
            "trigger": 80,
            "recover": 90,
            "severity": "info",
        },
        {
            "id": "a1",
            "metric": "x.y",
            "op": "lt",
            "trigger": -25,
            "recover": -30,
            "severity": "info",
        },
        {
            "id": "a1",
            "metric": "if.oper_status",
            "op": "not_healthy",
            "trigger": 1,
            "severity": "info",
        },
        {"id": "A!", "metric": "cpu.usage", "op": "gt", "trigger": 1, "severity": "info"},
        {"id": "a1", "metric": "cpu.usage", "op": "gt", "trigger": 1, "severity": "urgent"},
        {
            "id": "a1",
            "metric": "cpu.usage",
            "op": "gt",
            "trigger": 1,
            "severity": "info",
            "oid": "1.3.6",
        },
    ):
        with pytest.raises(ValidationError):
            RuleSpec(**bad)  # type: ignore[arg-type]
