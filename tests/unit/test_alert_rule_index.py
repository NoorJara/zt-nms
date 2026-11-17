# ruff: noqa: E501
"""Audit #9: the operator's rules are indexed once per pass. The index must choose exactly what the
old per-item scan of the whole list chose (precedence global < lote < nodo < ítem, inherited
disabling, ties inside a layer), and be faster with many batches and items. The old implementation is
kept here, verbatim, as the reference."""

import random
import time

from ztnms.core.alert_rules import Rule, RuleSpec
from ztnms.core.models import AlertRule
from ztnms.modules.alerting import rules as ar
from ztnms.modules.alerting.evaluator import Evaluator, RuleIndex

DEFAULTS = [
    RuleSpec(id="cpu-w", metric="cpu.usage", op="gt", trigger=80, recover=70, severity="warning"),
    RuleSpec(id="cpu-c", metric="cpu.usage", op="gt", trigger=95, recover=90, severity="critical"),
]
METRICS = ("cpu.usage", "mem.usage", "if.errors")


def _legacy_in_scope(rule: AlertRule, kind: str, scope_id: int, batch: str | None) -> bool:
    if kind == "global":
        return True
    if kind == "lote":
        return batch is not None and rule.scope_value == batch
    return rule.scope_id == scope_id


def legacy_rules_for(ev: Evaluator, metric: str, operator: list[AlertRule], node_id: int,
                     item_id: int, batch: str | None) -> list[Rule]:  # fmt: skip
    """The implementation before the index (scans the whole operator list for every layer)."""
    current = ar.merge(
        [
            ar.spec_rules(ev.defaults, metric, source="default", prefix="default"),
            ar.device_rules(metric, {}),
            ar.spec_rules([], metric, source="vendor", prefix="vendor"),
        ]
    )
    for kind, scope_id in (("global", 0), ("lote", 0), ("node", node_id), ("item", item_id)):
        layer = [r for r in operator if r.metric_key == metric and r.scope_kind == kind
                 and _legacy_in_scope(r, kind, scope_id, batch)]  # fmt: skip
        rules = [ev._db_rule(r) for r in layer if r.enabled]
        tomb = {(r.severity, r.op) for r in layer if not r.enabled}
        current = ar.apply_layer(current, rules, tomb)
    return current


_ids = iter(range(1, 10**9))


def _rule(metric: str, kind: str, trigger: float, *, severity: str = "warning", scope_id: int = 0,
          batch: str | None = None, enabled: bool = True, op: str = "gt") -> AlertRule:  # fmt: skip
    return AlertRule(
        id=next(_ids), name=f"{kind}-{trigger}", metric_key=metric, scope_kind=kind,
        scope_id=scope_id, scope_value=batch, op=op, trigger=trigger, recover=trigger - 5,
        for_s=0, severity=severity, enabled=enabled,
    )  # fmt: skip


def _signature(rules: list[Rule]) -> list[tuple[object, ...]]:
    return [
        (r.key, r.metric, r.op, r.trigger, r.recover, r.for_s, r.severity, r.source) for r in rules
    ]


def _ev() -> Evaluator:
    return Evaluator(None, defaults=DEFAULTS)  # type: ignore[arg-type]


def test_the_index_chooses_what_the_scan_chose_in_every_layer() -> None:
    """A batch rule, a node exception and an item exception, plus an inherited disabling and ties."""
    ev = _ev()
    m = "cpu.usage"
    operator = [
        _rule(m, "global", 90),
        _rule(m, "lote", 60, batch="b1"),
        _rule(m, "lote", 65, batch="b1"),  # tie in the same slot and layer: the later one wins
        _rule(m, "lote", 99, severity="critical", batch="b1"),
        _rule(m, "node", 50, scope_id=7),  # exception for node 7
        _rule(
            m, "node", 0, severity="critical", scope_id=7, enabled=False
        ),  # inherited: turns off the critical slot
        _rule(m, "item", 30, scope_id=700),  # exception for item 700
        _rule("mem.usage", "lote", 10, batch="b1"),  # another metric never leaks in
    ]
    index = RuleIndex(operator)
    cases = [
        (7, 700, "b1"),  # node and item exceptions, batch rule
        (7, 701, "b1"),  # node exception only
        (8, 700, "b1"),  # item exception on another node (item ids are unique: scope is the item)
        (8, 801, "b1"),  # batch rule only
        (8, 801, "b2"),  # other batch: global only
        (8, 801, None),  # no batch
        (7, 0, None),  # the node-level pass (node.status style: item 0)
    ]
    for metric in METRICS:
        for node_id, item_id, batch in cases:
            old = legacy_rules_for(ev, metric, operator, node_id, item_id, batch)
            new = ev.rules_for(metric, {}, [], index, node_id, item_id, batch)
            assert _signature(new) == _signature(old), (metric, node_id, item_id, batch)
            assert _signature(
                ev.rules_for(metric, {}, [], operator, node_id, item_id, batch)
            ) == _signature(old)  # a plain list still works
    chosen = {(r.severity, r.trigger) for r in ev.rules_for(m, {}, [], index, 7, 700, "b1")}
    assert chosen == {
        ("warning", 30)
    }  # item beats node beats batch beats global; critical removed by the node tombstone
    assert {(r.severity, r.trigger) for r in ev.rules_for(m, {}, [], index, 8, 801, "b1")} == {
        ("warning", 65),
        ("critical", 99),
    }


def _dataset(
    batches: int, nodes_per_batch: int, items_per_node: int
) -> tuple[list[AlertRule], list[tuple[str, int, int, str]]]:
    rnd = random.Random(2026)  # noqa: S311 - a reproducible dataset, not security
    operator: list[AlertRule] = []
    items: list[tuple[str, int, int, str]] = []
    node_id = item_id = 0
    for metric in METRICS:
        operator.append(_rule(metric, "global", 85))
    for b in range(batches):
        batch = f"batch-{b:03d}"
        for metric in METRICS:
            operator.append(_rule(metric, "lote", rnd.choice((55, 60, 70)), batch=batch))
            if rnd.random() < 0.3:
                operator.append(_rule(metric, "lote", 99, severity="critical", batch=batch))
        for _ in range(nodes_per_batch):
            node_id += 1
            if rnd.random() < 0.25:
                operator.append(_rule("cpu.usage", "node", rnd.choice((40, 75)), scope_id=node_id))
            if rnd.random() < 0.1:
                operator.append(
                    _rule(
                        "cpu.usage", "node", 0, severity="critical", scope_id=node_id, enabled=False
                    )
                )
            for k in range(items_per_node):
                item_id += 1
                metric = METRICS[k % len(METRICS)]
                if rnd.random() < 0.05:
                    operator.append(_rule(metric, "item", rnd.choice((20, 33)), scope_id=item_id))
                items.append((metric, node_id, item_id, batch))
    rnd.shuffle(operator)  # the list order is whatever the database returned
    return operator, items


def test_same_sample_same_rule_threshold_and_severity_before_and_after() -> None:
    ev = _ev()
    operator, items = _dataset(batches=12, nodes_per_batch=8, items_per_node=9)
    index = RuleIndex(operator)
    for metric, node_id, item_id, batch in items:
        old = legacy_rules_for(ev, metric, operator, node_id, item_id, batch)
        new = ev.rules_for(metric, {}, [], index, node_id, item_id, batch)
        assert _signature(new) == _signature(old), (metric, node_id, item_id, batch)
    assert len(items) == 12 * 8 * 9


def test_timing_with_many_batches_and_items_same_data_in_both_versions() -> None:
    ev = _ev()
    operator, items = _dataset(
        batches=30, nodes_per_batch=10, items_per_node=10
    )  # 3 000 items (14 400 measured 30.6 s vs 0.29 s)
    t0 = time.perf_counter()
    old = [legacy_rules_for(ev, m, operator, n, i, b) for m, n, i, b in items]
    t_old = time.perf_counter() - t0
    t0 = time.perf_counter()
    index = RuleIndex(operator)  # the cost of building it is inside the measure
    new = [ev.rules_for(m, {}, [], index, n, i, b) for m, n, i, b in items]
    t_new = time.perf_counter() - t0
    assert [_signature(x) for x in new] == [_signature(x) for x in old]
    print(f"\nrules={len(operator)} items={len(items)} scan={t_old:.2f}s index={t_new:.2f}s "
          f"speedup={t_old / t_new:.1f}x")  # fmt: skip
    assert t_new < t_old
