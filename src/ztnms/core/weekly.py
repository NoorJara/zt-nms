"""Weekly collection windows in local civil time."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FIELDS = frozenset({"poll_window", "rediscovery_window"})
CRITICAL = frozenset({"base", "alarms"})


def _minutes(value: str) -> int:
    hour, minute = value.split(":")
    if len(hour) != 2 or len(minute) != 2 or not hour.isdigit() or not minute.isdigit():
        raise ValueError("Use horas HH:MM.")
    h, m = int(hour), int(minute)
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError("Hora fuera de rango.")
    return h * 60 + m


@dataclass(frozen=True, slots=True)
class WeeklyWindow:
    days: frozenset[int]
    start: int
    end: int
    zone: ZoneInfo

    def allows(self, now: datetime) -> bool:
        local = now.astimezone(self.zone)
        day = local.isoweekday()
        minute = local.hour * 60 + local.minute
        if self.start < self.end:
            return day in self.days and self.start <= minute < self.end
        previous = (day - 2) % 7 + 1
        return (day in self.days and minute >= self.start) or (
            previous in self.days and minute < self.end
        )

    def next_open(self, now: datetime) -> datetime:
        if self.allows(now):
            return now
        minute = now.astimezone(UTC).replace(second=0, microsecond=0)
        # Walk actual instants so nonexistent or repeated hours follow the site's clock.
        for _ in range(15 * 24 * 60):
            minute += timedelta(minutes=1)
            if self.allows(minute):
                return minute
        raise ValueError("No se encontró una apertura en los próximos 15 días.")


@lru_cache(maxsize=256)
def parse(value: str | None) -> WeeklyWindow | None:
    if value is None or value == "siempre":
        return None
    try:
        days_text, range_text, zone_text = value.split()
        days = frozenset(map(int, days_text.split(",")))
        start_text, end_text = range_text.split("-")
        start, end = _minutes(start_text), _minutes(end_text)
        zone = ZoneInfo(zone_text)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Use días 1 a 7, HH:MM-HH:MM y una zona IANA válida.") from None
    if not days <= frozenset(range(1, 8)) or start == end:
        raise ValueError("Use días 1 a 7 y horas de apertura y cierre distintas.")
    return WeeklyWindow(days, start, end, zone)


def permits(value: str | None, now: datetime) -> bool:
    window = parse(value)
    return window is None or window.allows(now)
