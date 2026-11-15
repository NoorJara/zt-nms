# ruff: noqa: E501
"""Alerting: the batch layer sits between global and node and only reaches the nodes of its batch."""

from ztnms.core.alert_rules import RuleSpec
from ztnms.core.models import AlertRule
from ztnms.modules.alerting.evaluator import Evaluator

DEFAULT = RuleSpec(
    id="cpu-w", metric="cpu.usage", op="gt", trigger=80, recover=70, severity="warning"
)


def _rule(kind: str, trigger: float, *, scope_id: int = 0, value: str | None = None) -> AlertRule:
    return AlertRule(
        id=hash((kind, trigger)) % 10_000, name="r", metric_key="cpu.usage", scope_kind=kind,
        scope_id=scope_id, scope_value=value, op="gt", trigger=trigger, recover=trigger - 5,
        for_s=0, severity="warning", enabled=True,
    )  # fmt: skip


def _trigger(ev: Evaluator, operator: list[AlertRule], batch: str | None) -> float | None:
    rules = ev.rules_for("cpu.usage", {}, [], operator, 7, 0, batch)
    return rules[0].trigger if rules else None


def test_batch_layer_precedence_and_reach() -> None:
    ev = Evaluator(None, defaults=[DEFAULT])  # type: ignore[arg-type]
    glob, lote, node = (
        _rule("global", 90),
        _rule("lote", 60, value="b1"),
        _rule("node", 50, scope_id=7),
    )
    assert _trigger(ev, [], "b1") == 80  # the built-in default
    assert _trigger(ev, [glob], "b1") == 90
    assert _trigger(ev, [glob, lote], "b1") == 60  # batch beats global
    assert _trigger(ev, [glob, lote], "b2") == 90  # another batch: untouched
    assert _trigger(ev, [glob, lote], None) == 90  # a node with no batch: untouched
    assert _trigger(ev, [glob, lote, node], "b1") == 50  # node beats batch


def test_a_disabled_batch_rule_removes_the_inherited_slot() -> None:
    ev = Evaluator(None, defaults=[DEFAULT])  # type: ignore[arg-type]
    off = _rule("lote", 0, value="b1")
    off.enabled = False
    assert _trigger(ev, [off], "b1") is None
    assert _trigger(ev, [off], "b2") == 80
