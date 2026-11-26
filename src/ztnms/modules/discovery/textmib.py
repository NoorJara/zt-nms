"""Resolve OIDs from the text of a MIB when it does not compile (profile checks only).

Some vendor MIBs (several of Huawei's) do not compile with ``pysmi`` today. Their definitions are
still plain ASN.1 text: ``name OBJECT-TYPE ... ::= { parent N }``. This reads those assignments and
follows the parents across the modules of a directory, enough to confirm that a profile's table
names and entry OIDs exist. It does NOT understand types, syntax or semantics, and it is never used
at runtime: ``make profiles-check`` reports what it confirms as ``OK (text)``.
"""

from __future__ import annotations

import re
from pathlib import Path

_KINDS = (
    r"(?:OBJECT-TYPE|OBJECT-IDENTITY|MODULE-IDENTITY|OBJECT IDENTIFIER"
    r"|NOTIFICATION-TYPE|OBJECT-GROUP)"
)
_DEF = re.compile(
    rf"^\s*([A-Za-z][\w-]*)\s+{_KINDS}\b(.*?)::=\s*\{{\s*([^}}]+?)\s*\}}", re.M | re.S
)
_COMMENT = re.compile(r"--[^\n]*")
_STRING = re.compile(r'"[^"]*"')
_NUM = re.compile(r"^\d+$")
_WELL_KNOWN = {
    "iso": "1",
    "org": "1.3",
    "dod": "1.3.6",
    "internet": "1.3.6.1",
    "directory": "1.3.6.1.1",
    "mgmt": "1.3.6.1.2",
    "mib-2": "1.3.6.1.2.1",
    "experimental": "1.3.6.1.3",
    "private": "1.3.6.1.4",
    "enterprises": "1.3.6.1.4.1",
    "snmpV2": "1.3.6.1.6",
    "snmpModules": "1.3.6.1.6.3",
    "transmission": "1.3.6.1.2.1.10",
}


def parse(text: str) -> dict[str, list[str]]:
    """``{name: [parent-or-number, ...]}`` for every OID assignment in one MIB's text."""
    # quoted descriptions can hold anything, even a revised «::= { x 1 }» example: drop them first
    clean = _COMMENT.sub("", _STRING.sub('""', text))
    out: dict[str, list[str]] = {}
    for match in _DEF.finditer(clean):
        name, _body, parts = match.groups()
        tokens = re.findall(r"[A-Za-z][\w-]*(?:\(\d+\))?|\d+", parts)
        if tokens:
            out[name] = tokens
    return out


def load(directories: list[Path], modules: set[str]) -> dict[str, list[str]]:
    """Assignments of the named MIB files found in ``directories`` (the first copy wins)."""
    merged: dict[str, list[str]] = {}
    seen: set[str] = set()
    for d in directories:
        if not d.is_dir():
            continue
        for path in sorted(d.iterdir()):
            if path.name in modules and path.name not in seen and path.is_file():
                seen.add(path.name)
                for name, tokens in parse(path.read_text(errors="ignore")).items():
                    merged.setdefault(name, tokens)
    return merged


def resolve(name: str, defs: dict[str, list[str]], *, _depth: int = 0) -> str | None:
    """Numeric OID of ``name``, or None if a parent is unknown (a MIB that was not provided)."""
    if name in _WELL_KNOWN:
        return _WELL_KNOWN[name]
    tokens = defs.get(name)
    if tokens is None or _depth > 40:
        return None
    parts: list[str] = []
    for i, token in enumerate(tokens):
        sub = re.match(r"^([A-Za-z][\w-]*)\((\d+)\)$", token)
        if sub:
            parts.append(sub.group(2))
        elif _NUM.match(token):
            parts.append(token)
        elif i == 0:
            parent = resolve(token, defs, _depth=_depth + 1)
            if parent is None:
                return None
            parts.append(parent)
        else:
            return None
    return ".".join(parts)


_IMPORT_FROM = re.compile(r"\bFROM\s+([A-Za-z][\w-]*)")


def load_with_imports(directories: list[Path], module: str) -> dict[str, list[str]]:
    """Assignments of ``module`` and, recursively, of every module it IMPORTS that is available."""
    pending, seen = [module], set()
    merged: dict[str, list[str]] = {}
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        for d in directories:
            path = d / name
            if d.is_dir() and path.is_file():
                text = path.read_text(errors="ignore")
                for key, tokens in parse(text).items():
                    merged.setdefault(key, tokens)
                imports = text.split("IMPORTS", 1)[-1].split(";", 1)[0] if "IMPORTS" in text else ""
                pending += [m for m in _IMPORT_FROM.findall(imports) if m not in seen]
                break
    return merged


def column_names(table: str, columns: dict[str, int], defs: dict[str, list[str]]) -> dict[str, str]:
    """``{profile column: MIB object name}`` for the columns of ``table``'s entry (best effort)."""
    entries = [n for n, t in defs.items() if t == [table, "1"]]
    if not entries:
        return {}
    by_number = {
        int(t[1]): n
        for n, t in defs.items()
        if len(t) == 2 and t[0] == entries[0] and t[1].isdigit()
    }
    return {col: by_number[num] for col, num in columns.items() if num in by_number}
