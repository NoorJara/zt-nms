"""Pure interpretation of what a device returned (no I/O): scale, invalid markers, counters.

Counters are stored as a RATE per second. A decrease is a wrap for 32-bit counters; for 64-bit
counters (which never wrap in practice) it is a reset. A ``sysUpTime`` that went backwards means
the device rebooted: the sample is discarded and the baseline restarts (ARCHITECTURE 6.3)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MAX_RATE = 1e13  # per second: anything above is a glitch, not traffic


@dataclass(frozen=True, slots=True)
class Prev:
    raw: int
    at: float  # seconds (monotonic or epoch: only differences matter)
    uptime: int | None = None


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None  # «nan» / «inf» from a device are no data


def scaled(attrs: Mapping[str, Any], raw: Any) -> float | None:
    """Gauge value in its unit, or None when the device says "no data" (an ``invalid`` marker)."""
    num = _num(raw)
    if num is None or int(num) in (attrs.get("invalid") or ()):
        return None
    if "scale" in attrs:
        num *= float(attrs["scale"])
    sf = attrs.get("scale_from")
    if sf:
        # ENTITY-SENSOR-MIB SI scale recorded at discovery: units(9) = 10^0, milli(8) = 10^-3, ...
        scale = _num(sf.get("scale"))
        precision = _num(sf.get("precision")) or 0
        exponent = (int(scale) - 9) * 3 if scale is not None else 0
        num = num * (10**exponent) / (10 ** int(precision))
    return round(num, 4) if math.isfinite(num) else None  # a huge scale can overflow to inf


def counter_rate(
    prev: Prev | None, raw: int, at: float, uptime: int | None, bits: int
) -> tuple[float | None, Prev]:
    """(rate per second or None, the new baseline). Never raises."""
    now = Prev(raw, at, uptime)
    if prev is None:
        return None, now
    if uptime is not None and prev.uptime is not None and uptime < prev.uptime:
        return None, now  # the device rebooted
    dt = at - prev.at
    if dt <= 0:
        return None, prev
    delta = raw - prev.raw
    if delta < 0:
        if bits != 32:
            return None, now  # a 64-bit decrease is a reset
        delta += 2**bits
    rate = delta / dt
    if rate > MAX_RATE:
        return None, now
    return round(rate, 4), now
