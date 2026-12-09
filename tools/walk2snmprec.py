#!/usr/bin/env python3
"""Convert net-snmp walk output (tools/collect_walk.sh) to snmpsim .snmprec (``OID|tag|value``).

Python 3 standard library only (runs on a server without internet). Expects numeric OIDs and hex
strings (``snmpbulkwalk -On -Ox -Oe -Ot -OU``); continuation lines of long Hex-STRINGs are joined.

The output holds the real data of the device: it stays inside the operator's network. When it is
redirected to a file, that file is made readable by its owner only; if that cannot be done, nothing
is written and the exit code is 1. Through a pipe (``| tee``) the permissions are not controlled.

    python3 tools/walk2snmprec.py node.walk > node.snmprec
"""

from __future__ import annotations

import os
import re
import stat
import sys
from collections.abc import Iterable, Iterator

# net-snmp type label -> snmprec tag
TAGS = {
    "INTEGER": "2",
    "STRING": "4",
    "Hex-STRING": "4x",
    "OID": "6",
    "IpAddress": "64",
    "Counter32": "65",
    "Gauge32": "66",
    "Unsigned32": "66",
    "Timeticks": "67",
    "Opaque": "68",
    "Counter64": "70",
    "BITS": "4x",
    "Network Address": "64",
}
LINE_RE = re.compile(r"^\.?(?P<oid>\d+(?:\.\d+)+) = (?P<rest>.*)$")
TYPED_RE = re.compile(r"^(?P<type>[A-Za-z][\w -]*?): ?(?P<value>.*)$")
SKIP_RE = re.compile(r"^No (Such (Object|Instance)|more variables)")
HEX_RE = re.compile(r"^[0-9A-Fa-f]{2}( [0-9A-Fa-f]{2})*\s*$")


class ConversionError(Exception):
    pass


def _records(lines: Iterable[str]) -> Iterator[tuple[str, str]]:
    """Yield (oid, raw value text) joining continuation lines."""
    oid: str | None = None
    rest = ""
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line or line.startswith("#"):
            continue
        m = LINE_RE.match(line)
        if m:
            if oid is not None:
                yield oid, rest
            oid, rest = m.group("oid"), m.group("rest")
        elif oid is not None and HEX_RE.match(line.strip()):
            rest = f"{rest} {line.strip()}"
        elif oid is not None:
            rest = f"{rest}\n{line}"  # continuation of a quoted multi-line STRING
    if oid is not None:
        yield oid, rest


def _hex(value: str) -> str:
    return "".join(value.split()).lower()


def convert_record(oid: str, rest: str) -> str | None:
    rest = rest.strip()
    if SKIP_RE.match(rest):
        return None
    if rest == '""':
        return f"{oid}|4|"
    m = TYPED_RE.match(rest)
    if not m or m.group("type") not in TAGS:
        if re.fullmatch(r"\d+", rest):  # -Ot prints Timeticks as a bare number
            return f"{oid}|67|{rest}"
        raise ConversionError(f"unsupported value for {oid}: {rest[:60]!r}")
    kind, value = m.group("type"), m.group("value").strip()
    tag = TAGS[kind]
    if tag == "4x":
        return f"{oid}|4x|{_hex(value)}"
    if tag == "4":  # quoted STRING (when -Ox was not used): store as hex to stay lossless
        text = value[1:-1] if len(value) >= 2 and value[0] == value[-1] == '"' else value
        return f"{oid}|4x|{text.encode('utf-8').hex()}"
    if tag == "6":
        return f"{oid}|6|{value.lstrip('.')}"
    if tag == "64":
        if HEX_RE.match(value):  # Network Address in hex
            return f"{oid}|64|{'.'.join(str(int(b, 16)) for b in value.split())}"
        return f"{oid}|64|{value}"
    if tag == "68":
        return f"{oid}|4x|{_hex(value)}"
    number = re.match(r"-?\d+", value)
    if not number:
        raise ConversionError(f"non-numeric {kind} for {oid}: {value[:40]!r}")
    return f"{oid}|{tag}|{number.group(0)}"


def oid_key(oid: str) -> tuple[int, ...]:
    return tuple(int(x) for x in oid.split("."))


def convert(lines: Iterable[str]) -> list[str]:
    out: dict[str, str] = {}
    for oid, rest in _records(lines):
        record = convert_record(oid, rest)
        if record is not None:
            out[oid] = record  # duplicates (overlapping branches): last wins, identical anyway
    return [out[o] for o in sorted(out, key=oid_key)]


def _keep_private(fd: int) -> None:
    """``> file`` follows the shell umask: close that file to others before writing real data."""
    if stat.S_ISREG(os.fstat(fd).st_mode):
        os.fchmod(fd, 0o600)
        if stat.S_IMODE(os.fstat(fd).st_mode) & 0o077:  # a filesystem may ignore the change
            raise PermissionError("mode not applied")


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] in ("-h", "--help"):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        with open(argv[1], encoding="utf-8", errors="replace") as fh:
            records = convert(fh)
    except ConversionError:  # its message quotes the OID and the value of the device
        print("hay un valor que no se reconoce: no se escribió nada", file=sys.stderr)
        return 1
    try:
        _keep_private(sys.stdout.fileno())
    except OSError:
        print("no se pudo proteger el archivo de salida: no se escribió nada", file=sys.stderr)
        return 1
    try:
        sys.stdout.write("\n".join(records) + ("\n" if records else ""))
        sys.stdout.flush()
    except OSError:
        print("no se pudo escribir la salida completa: no la use", file=sys.stderr)
        return 1
    print(f"{len(records)} records", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
