"""Validate every profile against its test recordings (the ``validation`` blocks of the YAML).

    python -m ztnms.modules.discovery.validate [profiles_dir] [recordings_dir]

Adding a vendor/model = a YAML profile + a recording; this checks it without touching any code.
A case with ``discover: {category: count}`` also runs the discovery engine (generic base + the
profile's tables) on the recording and compares the catalog counts per category.

``--check-mib-names``: for every discover table whose label names a MIB object ("MIB-NAME object")
and whose MIB file is available locally (``mibs/ietf`` and, in development, the vendor MIBs of the
reference folder), check that the object's OID is the table's entry (development aid, ADR-031 D2).
"""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ztnms.core.policy import Category
from ztnms.modules.discovery.engine import Budget, discover
from ztnms.modules.discovery.fingerprint import Fingerprint, fingerprint
from ztnms.modules.discovery.profiles import Catalog, default_profiles_dir, load_catalog
from ztnms.modules.discovery.recording import RecordingAgent
from ztnms.modules.discovery.spec import TableSpec, load_base


@dataclass(frozen=True, slots=True)
class CaseResult:
    profile_id: str
    recording: str
    ok: bool
    problems: tuple[str, ...]
    result: Fingerprint | None


async def validate_catalog(catalog: Catalog, recordings: Path) -> list[CaseResult]:
    results: list[CaseResult] = []
    for profile in catalog.profiles:
        for case in profile.validation:
            path = recordings / case.recording
            if not path.is_file():
                results.append(
                    CaseResult(
                        profile.id, case.recording, False, (f"recording not found: {path}",), None
                    )
                )
                continue
            fp = await fingerprint(RecordingAgent(path), catalog)
            got = fp.as_dict()
            problems = []
            if fp.profile_id != profile.id:
                problems.append(f"profile_id: got {fp.profile_id!r}, expected {profile.id!r}")
            for key, expected in case.expect.items():
                if key not in got:
                    problems.append(f"{key}: unknown field")
                elif got[key] != expected:
                    problems.append(f"{key}: got {got[key]!r}, expected {expected!r}")
            if case.discover is not None:
                selected = catalog.get(fp.profile_id)
                tables = load_base(catalog.source) + list(selected.discover if selected else [])
                res = await discover(
                    RecordingAgent(path),
                    tables,
                    enabled_parts={c.value for c in Category},
                    budget=Budget(max_pdus=100_000, max_seconds=60, max_repetitions=25),
                )
                counts = res.counts()
                for category, expected_n in case.discover.items():
                    if counts.get(category) != expected_n:
                        got_n = counts.get(category)
                        problems.append(f"discover {category}: got {got_n}, expected {expected_n}")
            results.append(
                CaseResult(profile.id, case.recording, not problems, tuple(problems), fp)
            )
    return results


def _label_object(table: TableSpec) -> tuple[str, str] | None:
    parts = table.label.split()
    if len(parts) >= 2 and parts[0].isupper() and "-" in parts[0]:
        return parts[0], parts[1]
    return None


def _from_text(source: str, table: TableSpec, module: str, obj: str, dirs: list[Path]) -> str:
    """Fallback for a MIB that does not compile: resolve the object from the MIB's text."""
    from ztnms.modules.discovery import textmib

    defs = textmib.load_with_imports(dirs, module)
    if obj not in defs:
        return f"SKIP {source}:{table.id}: MIB {module} not available locally"
    oid = textmib.resolve(obj, defs)
    if oid is None:
        return f"SKIP {source}:{table.id}: {module}::{obj} found, its parents are not available"
    entry_ok = table.entry in (oid, f"{oid}.1")
    names = textmib.column_names(obj, table.columns, defs)
    cols = ", ".join(f"{c}={n}" for c, n in names.items())
    return (
        f"{'OK  ' if entry_ok else 'FAIL'} {source}:{table.id}: {module}::{obj} = {oid} (text)"
        + ("" if entry_ok else f" (entry {table.entry})")
        + (f" · columns: {cols}" if cols else "")
    )


def check_mib_names(tables: list[tuple[str, TableSpec]], mib_dirs: list[Path]) -> list[str]:
    """Problems found; tables whose MIB is not available locally are reported as unchecked."""
    from ztnms.modules.mibdb.compiler import compile_modules

    lines: list[str] = []
    wanted = {lo[0] for _, t in tables if (lo := _label_object(t))}
    have = {p.name for d in mib_dirs if d.is_dir() for p in d.iterdir()}
    compiled = compile_modules({}, sorted(wanted & have), fallback_dirs=mib_dirs)
    for source, table in tables:
        lo = _label_object(table)
        if lo is None:
            continue
        module, obj = lo
        res = compiled.get(module)
        data: Any = res.data if res is not None else None
        if isinstance(data, str):
            data = json.loads(data)
        if not data:
            lines.append(_from_text(source, table, module, obj, mib_dirs))
            continue
        node = data.get(obj)
        if not node:
            lines.append(f"FAIL {source}:{table.id}: {obj} not in {module}")
            continue
        oid = str(node.get("oid", ""))
        entry_ok = table.entry in (oid, f"{oid}.1") or (table.scalar and table.entry == oid)
        if not entry_ok and table.scalar:
            entry_ok = oid.startswith(table.entry + ".")
        lines.append(
            f"{'OK  ' if entry_ok else 'FAIL'} {source}:{table.id}: {module}::{obj} = {oid}"
            + ("" if entry_ok else f" (entry {table.entry})")
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    check_names = "--check-mib-names" in args
    args = [a for a in args if a != "--check-mib-names"]
    profiles = Path(args[0]) if args else default_profiles_dir()
    recordings = Path(args[1]) if len(args) > 1 else Path("lab/recordings")
    catalog = load_catalog(profiles)
    results = asyncio.run(validate_catalog(catalog, recordings))
    for r in results:
        status = "OK  " if r.ok else "FAIL"
        print(f"{status} {r.profile_id:24} {r.recording}")
        for problem in r.problems:
            print(f"       {problem}")
    without = [p.id for p in catalog.profiles if not p.validation]
    ok = sum(r.ok for r in results)
    print(f"\n{ok}/{len(results)} cases OK; profiles without recordings: {without}")
    names_ok = True
    if check_names:
        tables = [("base", t) for t in load_base(catalog.source)]
        tables += [(p.id, t) for p in catalog.profiles for t in p.discover]
        ref = Path("lab/reference/librenms/mibs")
        dirs = (
            [Path("mibs/ietf"), *sorted(d for d in ref.iterdir() if d.is_dir())]
            if (ref.is_dir())
            else [Path("mibs/ietf")]
        )
        if ref.is_dir():
            dirs.append(ref)
        print("\nMIB names of discover tables:")
        for line in check_mib_names(tables, dirs):
            print(f"  {line}")
            names_ok = names_ok and not line.startswith("FAIL")
    return 0 if all(r.ok for r in results) and names_ok else 1


if __name__ == "__main__":
    sys.exit(main())
