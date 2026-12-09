#!/usr/bin/env python3
"""Structural summary of the Huawei columns the zt-nms profile reads, WITHOUT any device value.

Python 3 standard library only, no network (runs on the operator's server).

    python3 tools/summarize_walk.py node.walk > resumen.txt

Input: the ``.walk`` of tools/collect_walk.sh (or a ``.snmprec``). Counts are taken as complete only
when ``<name>.meta``, next to ``<name>.walk``, carries the same capture mark, ends with the
collector's total and that total is the number of rows of the walk; otherwise every column is
marked. ``responde=no`` is said only when, in a complete capture, the query went well and found
nothing; after an error, a time limit or without that record the answer is ``responde=desconocido``.

For each column: whether it answered, its rows, their data type and the shape of their index. It
does not show that discovery works: filters, scales and thresholds depend on the values.
Every word printed is a constant of this file and the only variable data are row counts: no values,
texts, addresses, index numbers, names or file names. Rows outside the profile are ignored.

The input file DOES hold real data: it stays inside the operator's network.
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path

# (table, entry OID, index form, {column: name in the profile}); a test compares it with the profile
_HW = "1.3.6.1.4.1.2011.5.25."
TABLES: tuple[tuple[str, str, str, dict[int, str]], ...] = (
    ("hwEntityStateTable", _HW + "31.1.1.1.1", "numbers", {5: "cpu", 7: "mem", 11: "temp"}),
    (
        "hwOpticalModuleInfoTable",
        _HW + "31.1.1.3.1",
        "numbers",
        {
            5: "temp",
            7: "bias",
            8: "rx",
            9: "tx",
            13: "rx_low",
            14: "rx_high",
            15: "tx_low",
            16: "tx_high",
            20: "rx_low_warn",
            21: "rx_high_warn",
            22: "tx_low_warn",
            23: "tx_high_warn",
            24: "vendor_name",
            25: "part_number",
        },
    ),
    (
        "hwFanStatusTable",
        _HW + "31.1.1.10.1",
        "numbers",
        {6: "present", 7: "state", 8: "desc", 9: "name"},
    ),
    ("hwPwrStatusTable", _HW + "31.1.1.18.1", "numbers", {5: "present", 6: "state", 9: "desc"}),
    ("hwAlarmActiveTable", _HW + "180.1.8.1", "alarm", {2: "alarm_id", 3: "para"}),
    (
        "hwBgpPeerAddrFamilyTable",
        _HW + "177.1.1.1.1",
        "bgp",
        {2: "afi", 3: "safi", 4: "type", 6: "vrf"},
    ),
    (
        "hwPWVcTable",
        _HW + "119.4.1.1.1.1",
        "numbers",
        {1: "vc_id", 5: "status", 6: "in_label", 7: "out_label"},
    ),
)

# net-snmp label or snmprec tag -> what is printed
TYPES = {
    "INTEGER": "entero", "2": "entero",
    "OID": "OID", "6": "OID",
    "IpAddress": "IpAddress", "Network Address": "IpAddress", "64": "IpAddress",
    "Counter32": "Counter32", "65": "Counter32",
    "Gauge32": "Gauge32", "Unsigned32": "Gauge32", "66": "Gauge32",
    "Timeticks": "TimeTicks", "67": "TimeTicks",
    "Opaque": "Opaque", "68": "Opaque",
    "Counter64": "Counter64", "70": "Counter64",
}  # fmt: skip
OCTETS = ("STRING", "Hex-STRING", "BITS", "4", "4x")
UNKNOWN_TYPE = "no reconocido"
# InetAddressType -> (octets expected, what is printed)
PEERS = {
    1: (4, "IPv4"),
    2: (16, "IPv6"),
    3: (8, "IPv4 con zona"),
    4: (20, "IPv6 con zona"),
}
INET_DNS = 16
OTHER_SHAPE = "otra forma"
# status of a column query in the .meta -> (why a column without rows is unknown, note with rows)
CUT = {
    "time-limit": ("tiempo agotado", "conteo parcial: tiempo agotado"),
    "error": ("error al consultar", "conteo parcial: error al consultar"),
}
NO_RECORD = "no hay registro de la consulta"
# unfinished capture: (note of a column with rows, why a column without rows is unknown)
UNFINISHED = ("conteo sin comprobar: captura incompleta", "captura incompleta")
COMPLETE_LINE = "Captura: completa."
PARTIAL_LINE = "Captura: terminada CON FALLOS en alguna consulta; vea la nota de cada columna."
UNFINISHED_LINE = "Captura: INCOMPLETA o sin comprobar; los conteos no valen como resultado."
MISMATCH = "el .meta no concuerda con el walk"

OID_RE = re.compile(r"\d+(\.\d+)+")
WALK_RE = re.compile(r"^\.?(\d+(?:\.\d+)+) = (.*)$")
TYPED_RE = re.compile(r"^([A-Za-z][\w -]*?):(.*)$", re.DOTALL)
SKIP_RE = re.compile(r"^No (Such (Object|Instance)|more variables)")
MARK_RE = re.compile(r"^# captura ([0-9a-f]{16})$")
TOTAL_RE = re.compile(r"^# total lines: (\d{1,9})$")
QUERIES_RE = re.compile(r"^# consultas (\d{1,4})$")
SHA_RE = re.compile(r"^# sha256 ([0-9a-f]{64})$")
PLAN_RE = re.compile(r"^# plan (\d+(?:\.\d+)+)$")
META_RE = re.compile(
    r"^\S+\s+([\d.]+)\s+(\d{1,9}) lines\s+\d+s\s+(ok|absent|time-limit|error)(?=$|[ :])"
)


def _walk_records(lines: Iterable[str]) -> Iterator[tuple[str, str]]:
    oid, rest = "", ""
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line or line.startswith("#"):
            continue
        match = WALK_RE.match(line)
        if match:
            if oid:
                yield oid, rest
            oid, rest = match.group(1), match.group(2)
        elif oid:
            rest = f"{rest} {line.strip()}"  # long Hex-STRING or multi-line text
    if oid:
        yield oid, rest


def _octets_kind(label: str, value: str) -> str:
    try:
        if label in ("4x", "Hex-STRING", "BITS"):
            data = bytes.fromhex("".join(value.split()))
        else:
            data = value.strip().strip('"').encode("utf-8")
        text = data.decode("utf-8")
    except ValueError:
        return "binario"
    if not data:
        return "vacío"
    return "texto" if all(c.isprintable() or c in "\r\n\t" for c in text) else "binario"


def _walk_type(rest: str) -> str | None:
    rest = rest.strip()
    if SKIP_RE.match(rest):
        return None
    if rest == '""':
        return "vacío"
    match = TYPED_RE.match(rest)
    if match:
        label, value = match.group(1), match.group(2)
        if label in OCTETS:
            return _octets_kind(label, value)
        return TYPES.get(label, UNKNOWN_TYPE)
    return "TimeTicks" if rest.isdigit() else UNKNOWN_TYPE  # -Ot prints a bare number


def read(lines: list[str]) -> dict[str, str]:
    """OID -> data type. Values are looked at only to name their type, never kept."""
    first = next((line for line in lines if line and not line.startswith("#")), "")
    out: dict[str, str] = {}
    if "|" in first and " = " not in first:  # snmprec
        for line in lines:
            parts = line.rstrip("\r\n").split("|", 2)
            oid = parts[0].lstrip(".")
            if len(parts) == 3 and OID_RE.fullmatch(oid):
                tag = parts[1].split(":", 1)[0]
                kind = _octets_kind(tag, parts[2]) if tag in OCTETS else None
                out[oid] = kind or TYPES.get(tag, UNKNOWN_TYPE)
        return out
    for oid, rest in _walk_records(lines):
        kind = _walk_type(rest)
        if kind is not None:
            out[oid] = kind
    return out


def _counted(arcs: list[int]) -> bool:
    return bool(arcs) and arcs[0] == len(arcs) - 1 and all(a < 256 for a in arcs[1:])


def shape(form: str, index: list[int]) -> str:
    """Shape of an index; the answer is always one of a fixed set of phrases."""
    if form == "numbers":
        if len(index) >= 5:
            return "5 números o más"
        return "1 número" if len(index) == 1 else f"{len(index)} números"
    if form == "alarm":
        if len(index) == 1:
            return "1 número"
        return "nombre contado + número" if _counted(index[:-1]) else OTHER_SHAPE
    # bgp: instance.afi.safi.addressType.<length>.<address>
    if len(index) < 5 or not _counted(index[4:]):
        return OTHER_SHAPE
    kind, length = index[3], index[4]
    if kind == INET_DNS:
        return "4 números + nombre contado"
    expected = PEERS.get(kind)
    if expected is None or expected[0] != length:
        return OTHER_SHAPE
    return f"4 números + {expected[1]}"


def meta_status(path: Path) -> dict[str, tuple[str, int]]:
    """Column OID -> (status word, rows the collector saw); error texts are not read."""
    out: dict[str, tuple[str, int]] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = META_RE.match(line)
        if match:
            oid, rows, word = match.group(1), int(match.group(2)), match.group(3)
            if oid not in out or out[oid][0] not in CUT:  # a later "ok" does not erase a failure
                out[oid] = (word, rows)
    return out


def finished(meta: Path, lines: list[str], digest: str = "") -> bool:
    """The capture is whole: same mark in both files, the walk is byte for byte the one the
    collector closed (its digest), one record and one section per planned query, and as many rows
    as the .meta's final total. ``digest`` is the SHA-256 of the walk file."""
    recorded = meta.read_text(encoding="utf-8", errors="replace").splitlines()
    match = TOTAL_RE.match(recorded[-1]) if recorded else None
    mark = MARK_RE.match(lines[0]) if lines else None
    if not match or not mark or lines[0] not in recorded:
        return False
    # one announcement, one plan of N distinct queries, and exactly one record for each of them
    # (a header repeated or malformed, a duplicate or a missing record: the capture is not whole)
    heads = [r for r in recorded if r.startswith("# consultas")]
    plan_lines = [r for r in recorded if r.startswith("# plan")]
    announced = QUERIES_RE.match(heads[0]) if len(heads) == 1 else None
    plan = [m.group(1) for r in plan_lines if (m := PLAN_RE.match(r))]
    if not announced or len(plan) != len(plan_lines) or len(plan) != int(announced.group(1)):
        return False
    if len(set(plan)) != len(plan) or not plan:
        return False
    shas = [m.group(1) for r in recorded if (m := SHA_RE.match(r))]
    if len(shas) != 1 or sum(1 for r in recorded if r.startswith("# sha256")) != 1:
        return False
    if not digest or shas[0] != digest:  # a row edited, moved or cut after the capture
        return False
    records = [m.group(1) for r in recorded if (m := META_RE.match(r))]
    if sorted(records) != sorted(plan):
        return False
    return _rows_agree(recorded, lines, plan) and _total_agrees(match, lines)


SECTION_RE = re.compile(r"^# rama (\d+(?:\.\d+)+)$")


def _walk_rows(lines: list[str]) -> Counter[str]:
    rows: Counter[str] = Counter()
    for line in lines:
        m = WALK_RE.match(line.rstrip("\r\n"))
        if m and not SKIP_RE.match(m.group(2)):
            rows[m.group(1)] += 1
    return rows


def _total_agrees(total: re.Match[str], lines: list[str]) -> bool:
    return int(total.group(1)) == sum(_walk_rows(lines).values())


def _sections(lines: list[str]) -> dict[str, list[str]] | None:
    """OIDs of the rows under each ``# rama <oid>`` marker of the walk; None if one is repeated.
    Rows before the first marker (or in a walk without markers) belong to no branch."""
    out: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in lines:
        mark = SECTION_RE.match(line.rstrip("\r\n"))
        if mark:
            if mark.group(1) in out:
                return None
            current = out.setdefault(mark.group(1), [])
            continue
        m = WALK_RE.match(line.rstrip("\r\n"))
        if m and current is not None and not SKIP_RE.match(m.group(2)):
            current.append(m.group(1))
    return out


def _rows_agree(recorded: list[str], lines: list[str], plan: list[str]) -> bool:
    """Each query is read on its own, the columns of the profile included: one section per planned
    query, every row of the walk inside one of them and under its OID, none repeated, as many as the
    query's record says, and a record word that agrees with them (an "absent" has no rows, an "ok"
    has some). Overlapping branches are no problem: every branch has its own section."""
    sections = _sections(lines)
    if sections is None or set(sections) != set(plan):
        return False
    if _walk_rows(lines).total() != sum(len(rows) for rows in sections.values()):
        return False  # a row outside every section
    for r in recorded:
        m = META_RE.match(r)
        if not m:
            continue
        oid, declared, word = m.group(1), int(m.group(2)), m.group(3)
        rows = sections[oid]
        if any(not (o == oid or o.startswith(oid + ".")) for o in rows):
            return False
        if len(set(rows)) != len(rows) or len(rows) != declared:
            return False
        if (word == "absent" and rows) or (word == "ok" and not rows):
            return False
    return True


def verdict(rows: int, record: tuple[str, int] | None, complete: bool = True) -> tuple[str, str]:
    """(answer, note) of a column; both are fixed phrases."""
    if not complete:
        return ("sí", UNFINISHED[0]) if rows else ("desconocido", UNFINISHED[1])
    word, seen = record or ("", 0)
    if word in CUT:
        unknown, partial = CUT[word]
        return ("sí", partial) if rows else ("desconocido", unknown)
    if word and (seen != rows or (word == "ok") != bool(rows)):
        return "conflicto", MISMATCH  # the record and the rows disagree: neither is believed
    if rows:
        return "sí", "" if word else NO_RECORD
    return ("no", "") if word == "absent" else ("desconocido", NO_RECORD)


def _tally(counter: Counter[str]) -> str:
    return ", ".join(f"{name} x{n}" for name, n in sorted(counter.items()))


def summarize(records: dict[str, str], status: dict[str, tuple[str, int]], complete: bool) -> str:
    """``status`` holds every query of the run, also those outside the profile."""
    out = [
        "zt-nms: resumen estructural del perfil Huawei (sin valores del equipo)",
        "Solo nombres del perfil, conteos de filas, tipos de dato y formas de índice.",
        "Léalo antes de enviarlo. El walk del que sale SÍ tiene datos reales: no lo comparta.",
        "Dice qué columnas traen filas; no demuestra que el descubrimiento funcione.",
        COMPLETE_LINE if complete else UNFINISHED_LINE,
    ]
    state = len(out) - 1
    failed = any(word in CUT for word, _ in status.values())
    answers: Counter[str] = Counter()
    for table, entry, form, columns in TABLES:
        out += ["", f"{table}  {entry}"]
        for column, name in sorted(columns.items()):
            prefix = f"{entry}.{column}"
            types: Counter[str] = Counter()
            shapes: Counter[str] = Counter()
            for oid, kind in records.items():
                if oid.startswith(prefix + "."):
                    types[kind] += 1
                    shapes[shape(form, [int(a) for a in oid[len(prefix) + 1 :].split(".")])] += 1
            rows = sum(types.values())
            answer, note = verdict(rows, status.get(prefix), complete)
            answers[answer] += 1
            failed = failed or bool(note)
            line = f"  {column:>2} {name:<13} responde={answer} filas={rows}"
            if rows:
                line += f" | tipo: {_tally(types)} | índice: {_tally(shapes)}"
            if note:
                line += f" | {note}"
            out.append(line)
    if complete and failed:
        out[state] = PARTIAL_LINE
    out += [
        "",
        f"Columnas del perfil: {sum(answers.values())}. Con filas: {answers['sí']}; "
        f"sin filas: {answers['no']}; sin saber: {answers['desconocido']}"
        + (f"; en conflicto: {answers['conflicto']}." if answers["conflicto"] else "."),
    ]
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] in ("-h", "--help"):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        source = Path(argv[1])
        lines = source.read_text(encoding="utf-8", errors="replace").splitlines()
        records = read(lines)
        meta = source.with_suffix(".meta")
        recorded = source.suffix == ".walk" and meta.exists()
        status = meta_status(meta) if recorded else {}
        complete = recorded and finished(
            meta, lines, hashlib.sha256(source.read_bytes()).hexdigest()
        )
        columns = {f"{entry}.{c}" for _, entry, _, names in TABLES for c in names}
        if not records and not columns & status.keys():  # every query failing is still a result
            print("la entrada no tiene registros SNMP: no se generó el resumen", file=sys.stderr)
            return 1
        sys.stdout.write(summarize(records, status, complete))
    except Exception as exc:  # a traceback or message could quote real data
        print(f"no se pudo generar el resumen ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
