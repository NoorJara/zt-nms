"""Where the rules of an item come from, and how they are merged (ADR-036).

Layers, from least to most specific: built-in defaults (``alerts/default.yaml``) < the
transceiver's own limits (discovered) < the vendor profile (``alerts:``) < the operator's rules
(global, then node, then item). A more specific layer REPLACES the rules that have the same
severity and direction (a "slot"); a disabled operator rule removes its slot. Nothing here names
an OID or a device."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from ztnms.core.alert_rules import Rule, RuleSpec

# The thresholds a transceiver reports about itself (catalog item attrs["thresholds"], dBm).
DEVICE_LIMIT_KEYS = ("alarm_low", "warn_low", "warn_high", "alarm_high")
DEVICE_LIMIT_METRICS = ("optic.rx_power", "optic.tx_power")
# M11: the actual capacity of a radio link against the ceiling the device itself reports (the
# capacity of the selected maximum ACM profile, item attrs["thresholds"]["warn_low"]). It is a
# drop in modulation measured by the device's own numbers, not by an assumed order of ACM profiles.
CAPACITY_METRIC = "radio.capacity_actual"
DEVICE_HYSTERESIS = 1.0  # dB between the limit that opens and the one that closes


class RulesFileError(Exception):
    """A rules file is invalid. The message names the file and the problem."""


class RulesFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rules: list[RuleSpec]


def default_dir() -> Path:
    """ZTNMS_ALERTS_DIR, else the repository's alerts/ (development), else the image path."""
    env = os.environ.get("ZTNMS_ALERTS_DIR")
    if env:
        return Path(env)
    repo = Path(__file__).resolve().parents[4] / "alerts"
    return repo if repo.is_dir() else Path("/opt/ztnms/alerts")


def load_defaults(directory: Path | None = None) -> list[RuleSpec]:
    path = (directory or default_dir()) / "default.yaml"
    try:
        data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        parsed = RulesFile.model_validate(data)
    except (OSError, yaml.YAMLError) as exc:
        raise RulesFileError(f"{path.name}: {exc}") from None
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise RulesFileError(f"{path.name}: {details}") from None
    ids = [r.id for r in parsed.rules]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        raise RulesFileError(f"{path.name}: duplicate rule id(s) {dup}")
    return parsed.rules


def slot(rule: Rule) -> tuple[str, str]:
    """What a rule is about: its severity and direction. A more specific layer replaces the slot."""
    return (rule.severity, rule.op)


def device_rules(metric: str, attrs: Mapping[str, Any]) -> list[Rule]:
    """Rules from limits the transceiver reports about itself (coherent ones only)."""
    limits = attrs.get("thresholds") or {}
    if metric == CAPACITY_METRIC:
        ceiling = limits.get("warn_low")
        if not isinstance(ceiling, int | float) or ceiling <= 0:
            return []  # the device did not report a ceiling: no rule (the data decides)
        return [
            Rule(
                "device:capacity-below-max",
                metric,
                "lt",
                float(ceiling),
                float(ceiling),
                300,
                "warning",
                "Modulación por debajo de la máxima (capacidad menor que el techo del equipo)",
                "device",
            )
        ]
    if metric not in DEVICE_LIMIT_METRICS or not all(
        isinstance(limits.get(k), int | float) for k in DEVICE_LIMIT_KEYS
    ):
        return []
    lo_alarm, lo_warn, hi_warn, hi_alarm = (float(limits[k]) for k in DEVICE_LIMIT_KEYS)
    if not lo_alarm < lo_warn < hi_warn < hi_alarm:
        return []  # incoherent limits (seen on some devices): ignore, keep the defaults
    h = DEVICE_HYSTERESIS

    def mk(name: str, op: str, trigger: float, recover: float, severity: str) -> Rule:
        title = f"Potencia fuera de los límites del transceptor ({name})"
        return Rule(f"device:{name}", metric, op, trigger, recover, 300, severity, title, "device")

    return [
        mk("warn-low", "lt", lo_warn, lo_warn + h, "warning"),
        mk("alarm-low", "lt", lo_alarm, lo_alarm + h, "critical"),
        mk("warn-high", "gt", hi_warn, hi_warn - h, "warning"),
        mk("alarm-high", "gt", hi_alarm, hi_alarm - h, "critical"),
    ]


def merge(
    layers: Sequence[Sequence[Rule]], disabled: set[tuple[str, str]] | None = None
) -> list[Rule]:
    """Apply the layers in order (least to most specific); each replaces the slots it defines."""
    slots: dict[tuple[str, str], Rule] = {}
    for layer in layers:
        for rule in layer:
            slots[slot(rule)] = rule
    for gone in disabled or set():
        slots.pop(gone, None)
    return sorted(slots.values(), key=lambda r: r.key)


def spec_rules(specs: Sequence[RuleSpec], metric: str, *, source: str, prefix: str) -> list[Rule]:
    return [
        Rule.from_spec(s, source=source, prefix=prefix)
        for s in specs
        if s.metric == metric and s.enabled
    ]


def apply_layer(
    current: Sequence[Rule], rules: Sequence[Rule], disabled: set[tuple[str, str]] | None = None
) -> list[Rule]:
    """One more (more specific) layer on top of ``current``: its rules replace their slots and its
    tombstones (disabled operator rules) remove theirs. A later layer may define the slot again."""
    slots = {slot(r): r for r in current}
    for rule in rules:
        slots[slot(rule)] = rule
    for gone in disabled or set():
        slots.pop(gone, None)
    return sorted(slots.values(), key=lambda r: r.key)
