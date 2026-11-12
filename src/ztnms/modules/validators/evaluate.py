"""Pure judgement of live readings (no I/O): levels, optical power, interface and node status."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import StrEnum
from typing import Any

from ztnms.modules.validators.limits import PowerLimits


class Level(StrEnum):
    OK = "OK"
    DEGRADED = "DEGRADADO"
    DOWN = "DOWN"
    UNKNOWN = "SIN DATOS"


_ORDER = {Level.UNKNOWN: 0, Level.OK: 1, Level.DEGRADED: 2, Level.DOWN: 3}

# IF-MIB / MPLS MIB enumerations (RFC values), used only to name a state.
IF_STATUS = {1: "up", 2: "down", 3: "testing", 4: "unknown", 5: "dormant", 6: "notPresent",
             7: "lowerLayerDown"}  # fmt: skip
LDP_STATE = {1: "nonexistent", 2: "initialized", 3: "openrec", 4: "opensent", 5: "operational"}
LDP_OPERATIONAL = 5
PW_STATUS = {1: "up", 2: "down", 3: "testing", 4: "dormant", 5: "notPresent", 6: "lowerLayerDown"}
UP = 1


def worst(levels: Iterable[Level]) -> Level:
    """The most severe level; UNKNOWN only counts when nothing else is known."""
    known = [lv for lv in levels if lv is not Level.UNKNOWN]
    if known:
        return max(known, key=_ORDER.__getitem__)
    return Level.UNKNOWN


def effective_limits(base: PowerLimits, device: Mapping[str, Any] | None) -> PowerLimits:
    """The transceiver's own alarm/warning limits win when present and coherent."""
    if not device:
        return base
    d = {k: v for k, v in device.items() if isinstance(v, int | float)}
    keys = ("alarm_low", "warn_low", "warn_high", "alarm_high")
    if not all(k in d for k in keys):
        return base
    lo_alarm, lo_warn, hi_warn, hi_alarm = (float(d[k]) for k in keys)
    if lo_alarm < lo_warn < hi_warn < hi_alarm:
        return PowerLimits(
            degraded_below=lo_warn,
            down_below=lo_alarm,
            degraded_above=hi_warn,
            down_above=hi_alarm,
        )
    return base


def classify_power(dbm: float | None, limits: PowerLimits) -> Level:
    if dbm is None:
        return Level.UNKNOWN
    if dbm <= limits.down_below or dbm >= limits.down_above:
        return Level.DOWN
    if dbm < limits.degraded_below or dbm > limits.degraded_above:
        return Level.DEGRADED
    return Level.OK


def status_name(code: int | None, names: Mapping[int, str] = IF_STATUS) -> str | None:
    return None if code is None else names.get(code, str(code))


def classify_endpoint(
    *,
    admin: int | None,
    oper: int | None,
    rx: Level,
    tx: Level,
    errors_growing: bool | None,
) -> tuple[Level, list[str]]:
    """Level of one end of a link and the reasons (Spanish, shown to the operator)."""
    notes: list[str] = []
    if oper is None:
        return Level.UNKNOWN, ["sin lectura SNMP del estado"]
    if oper != UP:
        notes.append(f"estado operativo {status_name(oper)}")
        if admin is not None and admin != UP:
            notes.append(f"administrativo {status_name(admin)}")
        return Level.DOWN, notes
    levels = [Level.OK]
    if admin is not None and admin != UP:
        levels.append(Level.DEGRADED)
        notes.append(f"administrativo {status_name(admin)} pero operativo up")
    for name, lv in (("Rx", rx), ("Tx", tx)):
        if lv in (Level.DEGRADED, Level.DOWN):
            levels.append(Level.DEGRADED if lv is Level.DEGRADED else Level.DOWN)
            notes.append(f"potencia {name} {lv.value.lower()}")
    if errors_growing:
        levels.append(Level.DEGRADED)
        notes.append("errores o descartes en aumento")
    return worst(levels), notes


def node_status(
    *,
    reachable: bool,
    monitored: bool,
    levels: Iterable[Level],
    mpls_down: int,
    cpu: float | None,
    mem: float | None,
    cpu_warn: float,
    mem_warn: float,
) -> tuple[str, list[str]]:
    """UP / DOWN / WARNING / SIN MONITOREAR for a node, with the reasons."""
    if not monitored:
        return "SIN MONITOREAR", ["no tiene credencial SNMP aplicable"]
    if not reachable:
        return "DOWN", ["no responde por SNMP"]
    reasons: list[str] = []
    lv = list(levels)
    if any(x is Level.DOWN for x in lv):
        reasons.append("interfaces con vecino en DOWN")
    if any(x is Level.DEGRADED for x in lv):
        reasons.append("interfaces degradadas")
    if mpls_down:
        reasons.append(f"{mpls_down} elementos MPLS caídos")
    if cpu is not None and cpu >= cpu_warn:
        reasons.append(f"CPU {cpu:.0f}%")
    if mem is not None and mem >= mem_warn:
        reasons.append(f"RAM {mem:.0f}%")
    return ("WARNING" if reasons else "UP"), reasons


def site_status(statuses: Iterable[str]) -> str:
    states = list(statuses)
    if not states:
        return "SIN MONITOREAR"
    if all(s == "DOWN" for s in states):
        return "DOWN"
    if any(s in ("DOWN", "WARNING") for s in states):
        return "WARNING"
    if all(s == "SIN MONITOREAR" for s in states):
        return "SIN MONITOREAR"
    return "UP"
