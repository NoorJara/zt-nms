"""Alert rule model and the decision engine (M7, ADR-036). Pure: no I/O, no clock, no database.

A rule judges ONE kind of metric (``metric_key``), never a device. It has a trigger threshold and a
different recovery threshold (hysteresis) so a value hovering around the limit does not flap, and an
optional minimum duration. Several rules (e.g. warning and critical) may apply to one item: they
feed ONE alert whose severity follows the worst rule currently in breach."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Severity = Literal["critical", "warning", "info"]
Op = Literal["gt", "lt", "not_healthy"]
RANK = {"info": 1, "warning": 2, "critical": 3}
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")


class RuleSpec(BaseModel):
    """A rule as written in YAML (defaults, vendor profiles) or stored by the operator."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    metric: str = Field(pattern=r"^[a-z][a-z0-9_.]{1,63}$")
    op: Op
    trigger: float | None = None
    recover: float | None = None  # None = same as trigger (no hysteresis)
    for_s: int = Field(default=0, ge=0, le=86400)
    severity: Severity
    title: str | None = Field(default=None, max_length=120)
    enabled: bool = True

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not _ID_RE.match(value):
            raise ValueError(f"invalid rule id {value!r}")
        return value

    @model_validator(mode="after")
    def _numbers(self) -> RuleSpec:
        if self.op == "not_healthy":
            if self.trigger is not None or self.recover is not None:
                raise ValueError("a state rule (not_healthy) takes no thresholds")
            return self
        if self.trigger is None:
            raise ValueError(f"rule {self.id!r} needs a trigger threshold")
        if self.recover is not None:
            if self.op == "gt" and self.recover > self.trigger:
                raise ValueError(f"rule {self.id!r}: recover must be <= trigger for 'gt'")
            if self.op == "lt" and self.recover < self.trigger:
                raise ValueError(f"rule {self.id!r}: recover must be >= trigger for 'lt'")
        return self


@dataclass(frozen=True, slots=True)
class Rule:
    """A rule ready to evaluate (recover resolved)."""

    key: str  # stable identity, e.g. "default:cpu-high" or "db:12"
    metric: str
    op: str
    trigger: float | None
    recover: float | None
    for_s: int
    severity: str
    title: str
    source: str  # default | vendor | device | custom

    @classmethod
    def from_spec(cls, spec: RuleSpec, *, source: str, prefix: str) -> Rule:
        recover = spec.recover if spec.recover is not None else spec.trigger
        return cls(
            key=f"{prefix}:{spec.id}",
            metric=spec.metric,
            op=spec.op,
            trigger=spec.trigger,
            recover=recover,
            for_s=spec.for_s,
            severity=spec.severity,
            title=spec.title or spec.id,
            source=source,
        )


def fires(
    rule: Rule, value: float | None, text: str | None, healthy: frozenset[str] | None
) -> bool:
    """Is the rule in breach by its TRIGGER threshold?"""
    if rule.op == "not_healthy":
        return text is not None and healthy is not None and text not in healthy
    if value is None or rule.trigger is None:
        return False
    return value > rule.trigger if rule.op == "gt" else value < rule.trigger


def holds(
    rule: Rule, value: float | None, text: str | None, healthy: frozenset[str] | None
) -> bool:
    """Is an already-open breach still on, by the (looser) RECOVERY threshold?"""
    if rule.op == "not_healthy":
        return fires(rule, value, text, healthy)
    if value is None or rule.recover is None:
        return False
    return value > rule.recover if rule.op == "gt" else value < rule.recover


@dataclass(frozen=True, slots=True)
class Current:
    """The open alert of this item and metric, if any."""

    severity: str
    rule_key: str | None = None
    op: str | None = None  # side that holds it, known even if its rule is no longer in force


@dataclass(frozen=True, slots=True)
class Decision:
    action: Literal["none", "pending", "open", "change", "resolve"]
    severity: str | None = None
    rule: Rule | None = None
    pending_since: float | None = None


def decide(
    rules: list[Rule],
    value: float | None,
    text: str | None,
    healthy: frozenset[str] | None,
    current: Current | None,
    pending_since: float | None,
    now: float,
) -> Decision:
    """What to do with this reading. ``pending_since`` is when the breach started (None if not)."""
    if value is None and text is None:
        # no reading: never open, never resolve on silence (the node-down rule covers silence)
        return Decision("none", pending_since=pending_since)
    ordered = sorted(rules, key=lambda r: -RANK[r.severity])
    if current is not None:
        # hysteresis belongs to the side that opened the alert: the recovery band of a «high» rule
        # that never fired must not keep a «low» alert open (unknown rule: every side holds)
        sides = {current.op} if current.op else {r.op for r in rules if r.key == current.rule_key}
        in_breach = [
            r
            for r in ordered
            if fires(r, value, text, healthy)
            or (
                RANK[r.severity] <= RANK[current.severity]
                and (not sides or r.op in sides)
                and holds(r, value, text, healthy)
            )
        ]
        if not in_breach:
            return Decision("resolve")
        worst = in_breach[0]
        if worst.severity != current.severity:
            return Decision("change", worst.severity, worst)
        return Decision("none", worst.severity, worst)
    firing = [r for r in ordered if fires(r, value, text, healthy)]
    if not firing:
        return Decision("none", pending_since=None)  # the breach (if any) ended: timer resets
    started = pending_since if pending_since is not None else now
    ready = [r for r in firing if now - started >= r.for_s]
    if ready:
        return Decision("open", ready[0].severity, ready[0], pending_since=started)
    return Decision("pending", pending_since=started)
