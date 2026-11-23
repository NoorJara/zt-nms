"""Time boundaries for the isolated poller benchmark."""

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class BenchmarkWindow:
    start: datetime
    interval_s: int
    rounds: int

    @property
    def end(self) -> datetime:
        return self.start + timedelta(seconds=self.interval_s * self.rounds)

    @property
    def previous_slot(self) -> datetime:
        return self.start - timedelta(seconds=self.interval_s)

    def phase(self, instant: datetime) -> str:
        if instant < self.start:
            return "warmup"
        if instant >= self.end:
            return "drain"
        return "measurement"

    def round_for(self, instant: datetime, offset_s: int) -> int | None:
        if self.phase(instant) != "measurement":
            return None
        elapsed = instant - self.start - timedelta(seconds=offset_s)
        index = elapsed // timedelta(seconds=self.interval_s)
        return index if 0 <= index < self.rounds else None
