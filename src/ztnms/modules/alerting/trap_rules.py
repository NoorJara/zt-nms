"""Operator trap rules: matching, grouping and thresholds. Pure: no database, no clock, no network.

The same functions decide for a received trap and for the preview over saved ones, so what the
preview promises is what the receiver does. A rule is data the operator wrote: nothing here names
an equipment, a vendor or an enterprise OID.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ztnms.i18n import translate_text as _t

OID = re.compile(r"[0-2](?:\.(?:0|[1-9]\d{0,9})){1,63}\Z")
# the ASN.1 types the receiver records for numbers
NUMBER_TYPES = frozenset(
    "Integer Integer32 Unsigned32 Gauge32 Gauge Counter Counter32 Counter64 TimeTicks".split()  # noqa: SIM905
)
KINDS = {"number": "número", "text": "texto", "mac": "dirección MAC", "oid": "OID"}
OPERATORS: dict[str, tuple[str, ...]] = {
    "number": ("eq", "ne", "gt", "ge", "lt", "le", "exists"),
    "text": ("eq", "ne", "contains", "starts", "exists"),
    "mac": ("eq", "ne", "exists"),
    "oid": ("eq", "ne", "starts", "exists"),
}
OP_WORDS = {
    "eq": "igual a", "ne": "distinto de", "gt": "mayor que", "ge": "mayor o igual que",
    "lt": "menor que", "le": "menor o igual que", "contains": "contiene",
    "starts": "empieza por", "exists": "está presente",
}  # fmt: skip
SEVERITY_WORDS = {"critical": "crítica", "warning": "de aviso", "info": "informativa"}
MAX_EVENTS_KEPT = 50


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    oid: str = Field(max_length=255)
    kind: Literal["number", "text", "mac", "oid"]
    op: str = Field(max_length=10)
    value: str = Field(default="", max_length=200)

    @field_validator("oid")
    @classmethod
    def _oid(cls, v: str) -> str:
        v = v.strip().lstrip(".")
        if not OID.fullmatch(v):
            raise ValueError("el OID debe ser numérico (1.3.6.1…)")
        return v

    @model_validator(mode="after")
    def _compatible(self) -> Condition:
        if self.op not in OPERATORS[self.kind]:
            raise ValueError(
                f"«{OP_WORDS.get(self.op, self.op)}» no sirve para un dato de tipo "
                f"{KINDS[self.kind]}"
            )
        if self.op != "exists":
            if not self.value.strip():
                raise ValueError(f"falta el valor de la condición sobre {self.oid}")
            if self.kind == "number" and _number(self.value) is None:
                raise ValueError(f"«{self.value}» no es un número")
            if self.kind == "mac" and normalize_mac(self.value) is None:
                raise ValueError(f"«{self.value}» no es una dirección MAC")
        return self


class Key(BaseModel):
    """A varbind that tells one incident from another."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    oid: str = Field(max_length=255)
    kind: Literal["number", "text", "mac", "oid"] = "text"
    label: str = Field(default="", max_length=40)

    @field_validator("oid")
    @classmethod
    def _oid(cls, v: str) -> str:
        v = v.strip().lstrip(".")
        if not OID.fullmatch(v):
            raise ValueError("el OID debe ser numérico (1.3.6.1…)")
        return v

    @property
    def name(self) -> str:
        return self.label.strip() or self.oid


class Threshold(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    oid: str = Field(max_length=255)
    op: Literal["gt", "ge", "lt", "le"]
    value: float

    @field_validator("oid")
    @classmethod
    def _oid(cls, v: str) -> str:
        v = v.strip().lstrip(".")
        if not OID.fullmatch(v):
            raise ValueError("el OID debe ser numérico (1.3.6.1…)")
        return v


class Definition(BaseModel):
    """Everything a rule watches and when it raises its alarm."""

    model_config = ConfigDict(extra="forbid")
    scope_kind: Literal["global", "site", "node"] = "global"
    scope_id: int = Field(default=0, ge=0, le=2147483647)
    conditions: list[Condition] = Field(default_factory=list, max_length=8)
    group_by: list[Key] = Field(default_factory=list, max_length=4)
    mode: Literal["once", "count", "value"] = "once"
    count: int = Field(default=1, ge=1, le=1000)
    window_s: int = Field(default=300, ge=10, le=86400)
    threshold: Threshold | None = None
    recovery_oid: str = Field(default="", max_length=255)
    recovery_conditions: list[Condition] = Field(default_factory=list, max_length=4)

    @field_validator("recovery_oid")
    @classmethod
    def _recovery(cls, v: str) -> str:
        v = v.strip().lstrip(".")
        if v and not OID.fullmatch(v):
            raise ValueError("el OID de recuperación debe ser numérico")
        return v

    @model_validator(mode="after")
    def _coherent(self) -> Definition:
        if self.scope_kind != "global" and not self.scope_id:
            raise ValueError("elija el sitio o el equipo del alcance")
        if self.mode == "count" and self.count < 2:
            raise ValueError("«N ocurrencias» pide N de 2 o más")
        if self.mode == "value" and self.threshold is None:
            raise ValueError("indique el campo numérico y el umbral")
        return self

    @property
    def needed(self) -> int:
        return self.count if self.mode == "count" else 1


@dataclass(frozen=True, slots=True)
class Rule:
    id: int
    name: str
    family: str
    severity: str
    trap_oid: str
    definition: Definition


@dataclass(frozen=True, slots=True)
class Event:
    """A trap as the receiver stored it."""

    id: int
    at: datetime
    node_id: int | None
    site_id: int | None
    trap_oid: str
    varbinds: Sequence[dict[str, Any]]
    label: str = ""


def _number(text: str) -> float | None:
    try:
        value = float(str(text).strip())
    except (ValueError, OverflowError):
        return None
    return value if value == value and abs(value) != float("inf") else None


def normalize_mac(text: str) -> str | None:
    digits = re.sub(r"[\s:.\-]", "", str(text).strip().lower().removeprefix("0x"))
    if len(digits) != 12 or any(c not in "0123456789abcdef" for c in digits):
        return None
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def kind_of(varbind: dict[str, Any]) -> str:
    """The data type of a stored varbind (older records kept no type: text)."""
    stored = str(varbind.get("type") or "")
    if stored in NUMBER_TYPES:
        return "number"
    if stored == "ObjectIdentifier":
        return "oid"
    if stored == "OctetString" and varbind.get("hex"):
        return "mac"
    if not stored and _number(str(varbind.get("value", ""))) is not None:
        return "number"
    return "text"


def find(varbinds: Sequence[dict[str, Any]], oid: str) -> dict[str, Any] | None:
    """The varbind with this OID, or its first instance (``oid.<index>``)."""
    for v in varbinds:
        if v.get("oid") == oid:
            return v
    return next((v for v in varbinds if str(v.get("oid", "")).startswith(oid + ".")), None)


def read(varbind: dict[str, Any], kind: str) -> float | str | None:
    """The value as ``kind``, or None when this varbind cannot be read that way."""
    stored = str(varbind.get("type") or "")
    raw = str(varbind.get("value", ""))
    if kind == "number":
        return None if stored and stored not in NUMBER_TYPES else _number(raw)
    if kind == "mac":
        return normalize_mac(str(varbind.get("hex") or raw))
    return raw


def holds(condition: Condition, varbinds: Sequence[dict[str, Any]]) -> bool:
    found = find(varbinds, condition.oid)
    if found is None:
        return False
    if condition.op == "exists":
        return True
    actual = read(found, condition.kind)
    if actual is None:
        return False
    wanted: float | str | None
    if condition.kind == "number":
        wanted = _number(condition.value)
    elif condition.kind == "mac":
        wanted = normalize_mac(condition.value)
    else:
        wanted = condition.value.strip().lstrip(".") if condition.kind == "oid" else condition.value
    if wanted is None:
        return False
    if condition.op == "eq":
        return actual == wanted
    if condition.op == "ne":
        return actual != wanted
    if condition.op == "contains":
        return str(wanted).casefold() in str(actual).casefold()
    if condition.op == "starts":
        return str(actual).startswith(str(wanted))
    a, w = float(actual), float(wanted)
    return {"gt": a > w, "ge": a >= w, "lt": a < w, "le": a <= w}[condition.op]


def in_scope(definition: Definition, event: Event) -> bool:
    if definition.scope_kind == "node":
        return event.node_id == definition.scope_id
    if definition.scope_kind == "site":
        return event.site_id == definition.scope_id
    return True


def matches(rule: Rule, event: Event) -> bool:
    return (
        event.trap_oid == rule.trap_oid
        and event.node_id is not None
        and in_scope(rule.definition, event)
        and all(holds(c, event.varbinds) for c in rule.definition.conditions)
    )


def _disjoint(a: Condition, b: Condition) -> bool:
    """True when no single value can satisfy both conditions (same field, different exact value)."""
    if a.oid != b.oid or a.kind != b.kind or a.op != "eq" or b.op != "eq":
        return False
    if a.kind == "number":
        return _number(a.value) != _number(b.value)
    if a.kind == "mac":
        return normalize_mac(a.value) != normalize_mac(b.value)
    return a.value.strip() != b.value.strip()


def overlap_problem(trap_oid: str, definition: Definition) -> str | None:
    """Why this rule's opening and recovery can be the same reception, or None.

    The receiver records one outcome per (rule, reception): when a trap both opens and recovers
    the rule, only the recovery is kept and the alarm never opens."""
    if not definition.recovery_oid or definition.recovery_oid != trap_oid:
        return None
    for a in definition.conditions:
        for b in definition.recovery_conditions:
            if _disjoint(a, b):
                return None
    return (
        "La apertura y la recuperación usan el mismo OID y sus condiciones pueden cumplirse con "
        "el mismo trap: la alarma nunca se abriría. Distíngalas con un valor distinto del mismo "
        "campo o use otro OID de recuperación."
    )


def recovers(rule: Rule, event: Event) -> bool:
    d = rule.definition
    return (
        bool(d.recovery_oid)
        and event.trap_oid == d.recovery_oid
        and event.node_id is not None
        and in_scope(d, event)
        and all(holds(c, event.varbinds) for c in d.recovery_conditions)
    )


@dataclass(frozen=True, slots=True)
class Group:
    """What makes an incident: ALWAYS the equipment, plus the fields the operator chose."""

    key: str
    values: dict[str, str]
    missing: tuple[str, ...] = ()


def group_of(rule: Rule, event: Event) -> Group:
    values: dict[str, str] = {}
    missing: list[str] = []
    for key in rule.definition.group_by:
        found = find(event.varbinds, key.oid)
        value = None if found is None else read(found, key.kind)
        if value is None or value == "":
            missing.append(key.name)
            continue
        values[key.name] = (
            str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
        )
    raw = f"{event.node_id}|" + "|".join(f"{k}={v}" for k, v in sorted(values.items()))
    if len(raw) > 120:
        raw = f"{event.node_id}|sha:{hashlib.sha256(raw.encode()).hexdigest()}"
    return Group(raw, values, tuple(missing))


def below_threshold(rule: Rule, event: Event) -> bool | None:
    """True: the value does not cross it. None: the field is not readable (incomplete)."""
    threshold = rule.definition.threshold
    if rule.definition.mode != "value" or threshold is None:
        return False
    found = find(event.varbinds, threshold.oid)
    value = None if found is None else read(found, "number")
    if value is None:
        return None
    v = float(value)
    crossed = {
        "gt": v > threshold.value, "ge": v >= threshold.value,
        "lt": v < threshold.value, "le": v <= threshold.value,
    }[threshold.op]  # fmt: skip
    return not crossed


@dataclass(slots=True)
class SimGroup:
    key: str
    values: dict[str, str]
    node_id: int | None
    label: str
    matches: int = 0
    best_in_window: int = 0
    alarms: int = 0
    open: bool = False
    pending: list[datetime] = field(default_factory=list)
    events: list[int] = field(default_factory=list)


@dataclass(slots=True)
class Simulation:
    considered: int = 0
    matched: int = 0
    incomplete: list[tuple[int, tuple[str, ...]]] = field(default_factory=list)
    below: int = 0
    recovered: int = 0
    alarms: int = 0
    examples: list[Event] = field(default_factory=list)
    groups: dict[str, SimGroup] = field(default_factory=dict)

    @property
    def verdict(self) -> str:
        if not self.matched and not self.recovered:
            if self.incomplete:
                return "Hay traps del tipo, pero les faltan campos requeridos: ninguno cuenta."
            if self.below:
                return "Hay coincidencias, pero ningún valor cruza el umbral."
            return "Ningún trap guardado coincide con la regla."
        if not self.alarms:
            return "Hay coincidencias, pero no alcanzan el umbral: no se habría generado alarma."
        return f"Se habrían generado {self.alarms} alarma(s)."


def simulate(rule: Rule, events: Sequence[Event], limit_examples: int = 5) -> Simulation:
    """What the rule would have done with these traps, oldest first. Writes nothing."""
    out = Simulation()
    window = timedelta(seconds=rule.definition.window_s)
    for event in sorted(events, key=lambda e: (e.at, e.id)):
        out.considered += 1
        is_recovery = recovers(rule, event)
        if is_recovery:
            group = group_of(rule, event)
            found = out.groups.get(group.key)
            if not group.missing and found is not None:
                if found.open:
                    out.recovered += 1
                found.open, found.pending = False, []
            # like the receiver: a reception that recovers the rule never also opens it
            continue
        if not matches(rule, event):
            continue
        group = group_of(rule, event)
        crossed = below_threshold(rule, event)
        if group.missing or crossed is None:
            missing = group.missing or ("campo del umbral",)
            out.incomplete.append((event.id, missing))
            continue
        if crossed:
            out.below += 1
            continue
        out.matched += 1
        if len(out.examples) < limit_examples:
            out.examples.append(event)
        state = out.groups.setdefault(
            group.key, SimGroup(group.key, group.values, event.node_id, event.label)
        )
        state.matches += 1
        state.events.append(event.id)
        if state.open:
            continue
        state.pending = [t for t in state.pending if event.at - t < window] + [event.at]
        in_window = len(state.pending) if rule.definition.mode == "count" else 1
        state.best_in_window = max(state.best_in_window, in_window)
        if in_window >= rule.definition.needed:
            state.open, state.pending = True, []
            state.alarms += 1
            out.alarms += 1
    return out


def span(seconds: int) -> str:
    if seconds % 3600 == 0:
        return f"{seconds // 3600} h"
    if seconds % 60 == 0:
        return f"{seconds // 60} min"
    return f"{seconds} s"


def condition_words(condition: Condition) -> str:
    tail = "" if condition.op == "exists" else f" {condition.value}"
    return f"{condition.oid} {_t(OP_WORDS[condition.op])}{tail}"


def why_words(
    name: str,
    trap_oid: str,
    asked: dict[str, Any] | None,
    counted: int,
    first: datetime | None,
    last: datetime | None,
    total: int,
    group: dict[str, str],
) -> str:
    """In plain words, what opened an alarm of a rule."""
    who = _t(" del mismo equipo") + "".join(f", {k} {v}" for k, v in group.items())
    if asked is None:
        said = f"La abrió la regla «{name}»; su definición ya no está disponible."
    elif asked.get("mode") == "count":
        said = (
            f"La regla «{name}» pide {asked['needed']} traps {trap_oid} en "
            f"{span(int(asked['window_s']))}{who}."
        )
    elif asked.get("mode") == "value" and asked.get("threshold"):
        t = asked["threshold"]
        said = (
            f"La regla «{name}» pide un trap {trap_oid}{who} con {t['oid']} "
            f"{OP_WORDS[t['op']]} {t['value']:g}."
        )
    else:
        said = f"La regla «{name}» pide una sola recepción del trap {trap_oid}{who}."
    if asked and asked.get("conditions"):
        said += " Condiciones: " + "; ".join(asked["conditions"]) + "."
    if counted and first is not None and last is not None:
        if counted > 1:
            seconds = int((last - first).total_seconds())
            took = f"{seconds} s" if seconds < 120 else f"{seconds // 60} min"
            said += (
                f" Se abrió con {counted} recepciones entre {first:%H:%M:%S} y {last:%H:%M:%S} "
                f"UTC del {first:%Y-%m-%d} ({took})."
            )
        else:
            said += f" Se abrió con la recepción de las {first:%H:%M:%S} UTC del {first:%Y-%m-%d}."
    later = total - counted
    if later > 0:
        added = "se sumó 1 más" if later == 1 else f"se sumaron {later} más"
        said += f" Después {added}: {total} en total en la misma alarma."
    return said


def describe(rule: Rule, scope: str = "") -> list[str]:
    """In plain words: what fires the rule, how events are grouped and how it closes."""
    d = rule.definition
    where = (
        scope
        or {
            "global": _t("cualquier equipo"),
            "site": _t("el sitio elegido"),
            "node": _t("el equipo elegido"),
        }[d.scope_kind]
    )
    if d.mode == "count":
        when = _t("lleguen %(n)s veces en %(span)s") % {"n": d.count, "span": span(d.window_s)}
    elif d.mode == "value" and d.threshold is not None:
        t = d.threshold
        when = _t("llegue una vez con %(oid)s %(op)s %(value)s") % {
            "oid": t.oid, "op": _t(OP_WORDS[t.op]), "value": f"{t.value:g}",
        }  # fmt: skip
    else:
        when = _t("llegue una sola vez")
    only = (
        " "
        + _t("y cumplan: %(conditions)s")
        % {"conditions": "; ".join(condition_words(c) for c in d.conditions)}
        if d.conditions
        else ""
    )
    keys = " + ".join([_t("equipo"), *[k.name for k in d.group_by]])
    out = [
        _t(
            "Disparará una alarma %(severity)s «%(name)s» cuando %(when)s traps %(oid)s "
            "desde %(where)s%(only)s."
        )
        % {
            "severity": _t(SEVERITY_WORDS[rule.severity]),
            "name": rule.name,
            "when": when,
            "oid": rule.trap_oid,
            "where": where,
            "only": only,
        },
        _t(
            "Cada incidencia se identifica por %(keys)s: las repeticiones actualizan su alarma "
            "abierta y otra combinación abre una alarma distinta."
        )
        % {"keys": keys},
    ]
    if d.group_by:
        out.append(_t("Un trap al que le falte alguno de esos campos no cuenta y se informa."))
    if d.recovery_oid:
        back = "; ".join(condition_words(c) for c in d.recovery_conditions)
        out.append(
            _t(
                "Se cierra sola al recibir el trap %(oid)s%(back)s para el mismo %(keys)s, "
                "o a mano. El silencio no la cierra."
            )
            % {
                "oid": d.recovery_oid,
                "back": " " + _t("con %(conditions)s") % {"conditions": back} if back else "",
                "keys": keys,
            }
        )
    else:
        out.append(_t("Se cierra solo a mano: el silencio no demuestra que se haya recuperado."))
    return out


def _catalog_only() -> None:  # never called: lets the extractor harvest these words
    _t("texto")
    _t("igual a")
    _t("distinto de")
    _t("mayor que")
    _t("mayor o igual que")
    _t("menor que")
    _t("menor o igual que")
    _t("contiene")
    _t("empieza por")
    _t("está presente")
    _t("crítica")
    _t("de aviso")
    _t("informativa")
