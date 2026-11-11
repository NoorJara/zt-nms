"""Offline SNMP agent backed by a snmpsim ``.snmprec`` file (``OID|tag|value``).

Used to validate profiles against recordings without a network: the same file format the lab
serves. Supports the tags fingerprinting needs (strings, hex strings, OIDs, numbers, snmpsim
``numeric`` variations); unknown OIDs answer None like noSuchObject.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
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


class RecordingAgent:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._data: dict[str, str | int | None] = {}
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split("|", 2)
            if len(parts) == 3:
                self._data[parts[0].lstrip(".")] = _decode(parts[1], parts[2])

    async def get(self, oids: Sequence[str]) -> Mapping[str, str | int | None]:
        return {oid: self._data.get(oid.lstrip(".")) for oid in oids}
