"""Offline SNMP agent backed by a snmpsim ``.snmprec`` file (``OID|tag|value``).

Used to validate profiles against recordings without a network: the same file format the lab
serves. Supports the tags fingerprinting needs (strings, hex strings, OIDs, numbers, snmpsim
``numeric`` variations); unknown OIDs answer None like noSuchObject.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path


def _decode(tag: str, value: str) -> str | int | None:
    base, _, variation = tag.partition(":")
    if variation:  # e.g. 65:numeric|rate=..,initial=..
        settings = dict(part.split("=", 1) for part in value.split(",") if "=" in part)
        return int(float(settings.get("initial", "0")))
    if base == "4x":
        raw = bytes.fromhex(value)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.hex(":")
        return text if all(ch.isprintable() or ch in "\r\n\t" for ch in text) else raw.hex(":")
    if base == "4":
        return value
    if base == "6":
        return value.lstrip(".")
    if base == "64":
        return value
    try:
        return int(value)
    except ValueError:
        return value


def _key(oid: str) -> tuple[int, ...]:
    return tuple(int(p) for p in oid.split(".") if p.isdigit())


@dataclass(frozen=True, slots=True)
class RecordedWalk:
    rows: list[tuple[str, str | int | None]]
    pdus: int
    complete: bool


class RecordingAgent:
    """GET and bounded GETBULK walks over a recording; PDUs are counted like a real agent would
    need them (one per ``max_repetitions`` rows, plus the one that leaves the subtree)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._data: dict[str, str | int | None] = {}
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split("|", 2)
            if len(parts) == 3:
                self._data[parts[0].lstrip(".")] = _decode(parts[1], parts[2])
        self._sorted = sorted(self._data, key=_key)
        self.pdus = 0

    async def get(self, oids: Sequence[str]) -> Mapping[str, str | int | None]:
        self.pdus += 1
        return {oid: self._data.get(oid.lstrip(".")) for oid in oids}

    async def walk(
        self,
        root: str,
        *,
        max_pdus: int = 50,
        max_seconds: float = 20.0,
        max_repetitions: int = 25,
    ) -> RecordedWalk:
        root = root.strip(".")
        prefix = root + "."
        rows = [(o, self._data[o]) for o in self._sorted if o.startswith(prefix)]
        needed = len(rows) // max(1, max_repetitions) + 1
        if needed > max_pdus:
            kept = rows[: max_pdus * max_repetitions]
            self.pdus += max_pdus
            return RecordedWalk(kept, max_pdus, False)
        self.pdus += needed
        return RecordedWalk(rows, needed, True)
