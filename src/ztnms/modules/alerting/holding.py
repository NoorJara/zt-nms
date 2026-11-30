"""The criterion that keeps a metric alert open, kept in the alert itself (``detail["holding"]``).

With it a resolution can be told apart: the reading met what held the alert (a recovery), or only
the configuration moved (a rule disabled, deleted, replaced or relaxed). Pure: no I/O."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ztnms.core.alert_rules import RANK, Rule
from ztnms.core.models import Alert, AlertRule

Holding = dict[str, Any]


def snapshot(rules: Sequence[Rule], rule: Rule, severity: str) -> Holding:
    """``rule`` and every rule of its side that can hold an alert of this severity (``decide``)."""
    side = {
        r.key: r for r in rules if r.op == rule.op and RANK[r.severity] <= RANK[severity]
    }  # fmt: skip
    side[rule.key] = rule
    return {
        "rule": rule.key,
        "op": rule.op,
        "rules": [
            {"key": r.key, "severity": r.severity, "op": r.op, "trigger": r.trigger,
             "recover": r.recover, "title": r.title}
            for r in sorted(side.values(), key=lambda r: r.key)
        ],
    }  # fmt: skip


def closes_at(held: Holding) -> float | None:
    """The reading that closes a numeric alert: the strictest recovery limit of those rules."""
    limits = [r["recover"] for r in held["rules"] if r["recover"] is not None]
    if not limits:
        return None
    return float(max(limits) if held["op"] == "lt" else min(limits))


def meets(
    held: Holding, value: float | None, text: str | None, healthy: frozenset[str] | None
) -> bool:
    """Does this reading satisfy the criterion that held the alert open?"""
    if held["op"] == "not_healthy":
        return text is not None and healthy is not None and text in healthy
    limit = closes_at(held)
    if value is None or limit is None:
        return False
    return value >= limit if held["op"] == "lt" else value <= limit


def inferred(alert: Alert, rules: Sequence[Rule], opened_by: str | None) -> Holding | None:
    """For an alert opened before the criterion was kept. It saved only the thresholds of the rule
    that opened it, so the criterion is known only if that same rule still holds the alert, still
    says them and was the only one that could hold it. A numeric alert that moved to another rule,
    saved nothing, or had a lower rule of its side (every critical one may have had it; its limits
    were never saved, and one deleted since leaves no trace) has no criterion that can be
    verified; a state rule (``not_healthy``) has no thresholds to move."""
    mine = next((r for r in rules if r.key == alert.rule_key), None)
    if mine is None:
        return None
    if mine.op != "not_healthy":
        lower = any(r.op == mine.op and RANK[r.severity] < RANK[alert.severity] for r in rules)
        if lower or alert.severity == "critical":
            return None
        saved = (alert.detail.get("trigger"), alert.detail.get("recover"))
        if opened_by != mine.key or (mine.trigger, mine.recover) != saved:
            return None
    return snapshot(rules, mine, alert.severity)


def _tombstone(operator: Sequence[AlertRule], metric: str, severity: str, op: str) -> bool:
    return any(
        not r.enabled and (r.metric_key, r.severity, r.op) == (metric, severity, op)
        for r in operator
    )


def changes(
    held: Holding, rules: Sequence[Rule], operator: Sequence[AlertRule], metric: str
) -> list[str]:
    """What the operator (or the discovery, for device limits) did to those rules since."""
    now = {r.key: r for r in rules}
    stored = {f"db:{r.id}": r for r in operator}
    said = []
    for old in held["rules"]:
        name = f"«{old['title']}»"
        current = now.get(old["key"])
        if current is not None:
            if (current.trigger, current.recover) != (old["trigger"], old["recover"]):
                said.append(
                    f"se cambió la regla {name}: abría en {old['trigger']:g} y cerraba en "
                    f"{old['recover']:g}; ahora {current.trigger:g} y {current.recover:g}"
                    if old["trigger"] is not None and current.trigger is not None
                    else f"se cambió la regla {name}"
                )
            continue
        slot = next((r for r in rules if (r.severity, r.op) == (old["severity"], old["op"])), None)
        if old["key"].startswith("db:") and old["key"] not in stored:
            said.append(f"se eliminó la regla {name}")
        elif old["key"] in stored and not stored[old["key"]].enabled:
            said.append(f"se desactivó la regla {name}")
        elif slot is not None:
            limit = f" (cierra en {slot.recover:g})" if slot.recover is not None else ""
            said.append(f"se reemplazó la regla {name} por «{slot.title}»{limit}")
        elif _tombstone(operator, metric, old["severity"], old["op"]):
            said.append(f"se desactivó la regla {name}")
        else:
            said.append(f"la regla {name} dejó de aplicar")
    return said
