"""MIB source files: find the ASN.1 modules inside files, ZIP archives and folders.

Vendor archives rarely name files after their modules (``huawei-entity-extent.mib`` holds
``HUAWEI-ENTITY-EXTENT-MIB``) and some files hold several modules. Every module is therefore
re-keyed by the name in its ``DEFINITIONS ::= BEGIN`` header, which is what ``IMPORTS ... FROM``
refers to: dependencies between files resolve by module name, whatever the files are called.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

_HEADER_RE = re.compile(
    r"^[ \t]*([A-Za-z][A-Za-z0-9-]*)[ \t\r\n]+(?:PIB-)?DEFINITIONS[ \t\r\n]*"
    r"(?:(?:IMPLICIT|EXPLICIT|AUTOMATIC)[ \t]+TAGS[ \t\r\n]*)?::=[ \t\r\n]*BEGIN\b",
    re.MULTILINE,
)
_COMMENT_RE = re.compile(r"--.*?(?:--|$)", re.MULTILINE)
_IMPORTS_RE = re.compile(r"\bIMPORTS\b(.*?);", re.DOTALL)
_FROM_RE = re.compile(r"\bFROM[ \t\r\n]+([A-Za-z][A-Za-z0-9-]*)")
_SKIP_SUFFIXES = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".png", ".jpg", ".gif", ".exe", ".dll", ".zip",
    ".gz", ".tar", ".7z", ".rar", ".py", ".pyc", ".json", ".yaml", ".yml", ".html", ".htm",
}  # fmt: skip

# Macro-definition modules that pysmi knows natively (never "missing").
BUILTIN_MACRO_MODULES = frozenset(
    {"RFC-1212", "RFC-1215", "RFC1065-SMI", "RFC1158-MIB", "SNMPv2-TM", "ASN1", "ASN1-ENUMERATION"}
)


class SourceError(Exception):
    """User-facing problem with an archive or folder (size limits, unreadable ZIP...)."""


@dataclass(frozen=True, slots=True)
class Limits:
    max_files: int = 50_000
    max_file_bytes: int = 16 * 1024 * 1024
    max_total_bytes: int = 768 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class MibText:
    name: str  # module name from the DEFINITIONS header
    filename: str  # where it was found (relative path inside the archive/folder)
    text: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def imports(self) -> frozenset[str]:
        return module_imports(self.text)


@dataclass
class SourceSet:
    modules: dict[str, MibText] = field(default_factory=dict)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (filename, reason)
    duplicates: list[tuple[str, str, str]] = field(default_factory=list)  # (module, kept, ignored)
    files_seen: int = 0

    def add_file(self, filename: str, data: bytes) -> None:
        self.files_seen += 1
        text = decode(data)
        if text is None:
            self.skipped.append((filename, "binario o codificación desconocida"))
            return
        found = split_modules(text)
        if not found:
            self.skipped.append((filename, "no contiene un módulo MIB (DEFINITIONS ::= BEGIN)"))
            return
        for name, body in found:
            kept = self.modules.get(name)
            if kept is not None:
                if kept.text != body:
                    self.duplicates.append((name, kept.filename, filename))
                continue
            self.modules[name] = MibText(name, filename, body)


def decode(data: bytes) -> str | None:
    if b"\x00" in data[:4096]:
        return None
    for enc in ("utf-8", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:  # latin-1 never fails; kept for clarity
            continue
    return None  # pragma: no cover


def _strip_comments(text: str) -> str:
    return _COMMENT_RE.sub("", text)


def split_modules(text: str) -> list[tuple[str, str]]:
    """``[(module name, module text), ...]`` for every module in ``text``."""
    clean = _strip_comments(text)
    names = [m.group(1) for m in _HEADER_RE.finditer(clean)]
    if not names:
        return []
    if len(names) == 1:
        return [(names[0], text)]
    # Several modules in one file: cut the ORIGINAL text at each header.
    starts = [m.start() for m in _HEADER_RE.finditer(text)]
    if len(starts) != len(names):  # a header hidden in a comment: keep it simple, whole text
        return [(names[0], text)]
    bounds = [*starts, len(text)]
    return [(names[i], text[bounds[i] : bounds[i + 1]]) for i in range(len(names))]


_DEF_RE = re.compile(
    r"^([ \t]*)([A-Za-z][A-Za-z0-9-]*)([ \t]+(?:OBJECT[ \t]+IDENTIFIER|OBJECT-TYPE|OBJECT-IDENTITY|"
    r"MODULE-IDENTITY|NOTIFICATION-TYPE|TRAP-TYPE|OBJECT-GROUP|NOTIFICATION-GROUP|"
    r"MODULE-COMPLIANCE|AGENT-CAPABILITIES|TEXTUAL-CONVENTION)\b|[ \t]*::=)"
)
# SMI clause keywords that also start lines ("SYNTAX OBJECT IDENTIFIER"): never symbol names.
_KEYWORDS = frozenset(
    {
        "SYNTAX", "ACCESS", "MAX-ACCESS", "MIN-ACCESS", "STATUS", "DESCRIPTION", "REFERENCE",
        "INDEX", "AUGMENTS", "DEFVAL", "UNITS", "OBJECT", "OBJECTS", "WRITE-SYNTAX", "VARIABLES",
        "ENTERPRISE", "CREATION-REQUIRES", "SEQUENCE", "MODULE", "GROUP", "DISPLAY-HINT",
        "LAST-UPDATED", "ORGANIZATION", "CONTACT-INFO", "REVISION", "MANDATORY-GROUPS",
        "SUPPORTS", "INCLUDES", "VARIATION", "PRODUCT-RELEASE", "NOTIFICATIONS", "BEGIN", "END",
        "IMPORTS", "EXPORTS", "FROM",
    }
)  # fmt: skip


def dedupe_definitions(text: str) -> tuple[str, list[str]]:
    """Rename repeated definitions of the same symbol inside one module (``X`` -> ``X-ztdup2``).

    Real vendor MIBs contain them (HUAWEI-MIB defines some product OIDs twice); net-snmp tolerates
    it, pysmi rejects the whole module, and then every module importing it fails too. References
    keep pointing to the first definition. Returns the text and the renamed symbols (report).
    """
    seen: dict[str, int] = {}
    renamed: list[str] = []
    lines = text.split("\n")
    in_description = False
    for i, line in enumerate(lines):
        code = line.split("--", 1)[0]
        if code.count('"') % 2 == 1:
            in_description = not in_description
            continue
        if in_description:
            continue
        m = _DEF_RE.match(code)
        if not m or m.group(2) in _KEYWORDS:
            continue
        name = m.group(2)
        seen[name] = seen.get(name, 0) + 1
        if seen[name] > 1:
            new = f"{name}-ztdup{seen[name]}"  # ASN.1 identifiers allow '-', not '_'

            lines[i] = line[: m.start(2)] + new + line[m.end(2) :]
            renamed.append(name)
    return "\n".join(lines), renamed


def module_imports(text: str) -> frozenset[str]:
    match = _IMPORTS_RE.search(_strip_comments(text))
    if not match:
        return frozenset()
    return frozenset(_FROM_RE.findall(match.group(1)))


def _wanted(name: str) -> bool:
    base = PurePosixPath(name)
    if any(part.startswith(".") or part == "__MACOSX" for part in base.parts):
        return False
    return base.suffix.lower() not in _SKIP_SUFFIXES


def from_zip(data: bytes, limits: Limits | None = None) -> SourceSet:
    """Read every MIB inside a ZIP (in memory; member names are never used as paths)."""
    limits = limits or Limits()
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise SourceError("El archivo no es un ZIP válido.") from exc
    out = SourceSet()
    total = 0
    with archive:
        members = [i for i in archive.infolist() if not i.is_dir() and _wanted(i.filename)]
        if len(members) > limits.max_files:
            raise SourceError(f"El ZIP tiene más de {limits.max_files} archivos.")
        for info in members:
            if info.file_size > limits.max_file_bytes:
                out.skipped.append((info.filename, "archivo demasiado grande"))
                continue
            total += info.file_size
            if total > limits.max_total_bytes:
                raise SourceError("El contenido descomprimido del ZIP es demasiado grande.")
            with archive.open(info) as fh:
                payload = fh.read(limits.max_file_bytes + 1)
            if len(payload) > limits.max_file_bytes:  # lying header (zip bomb)
                out.skipped.append((info.filename, "archivo demasiado grande"))
                continue
            out.add_file(info.filename, payload)
    return out


def _walk(root: Path) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if not path.is_symlink() and _wanted(name):
                yield path


def from_dir(root: Path, limits: Limits | None = None) -> SourceSet:
    """Read every MIB under ``root`` (recursively, symlinks ignored)."""
    limits = limits or Limits()
    if not root.is_dir():
        raise SourceError(f"La carpeta no existe: {root}")
    out = SourceSet()
    total = 0
    for n, path in enumerate(_walk(root)):
        if n >= limits.max_files:
            raise SourceError(f"La carpeta tiene más de {limits.max_files} archivos.")
        size = path.stat().st_size
        rel = path.relative_to(root).as_posix()
        if size > limits.max_file_bytes:
            out.skipped.append((rel, "archivo demasiado grande"))
            continue
        total += size
        if total > limits.max_total_bytes:
            raise SourceError("La carpeta es demasiado grande.")
        out.add_file(rel, path.read_bytes())
    return out


def from_files(files: Iterable[tuple[str, bytes]]) -> SourceSet:
    out = SourceSet()
    for filename, data in files:
        out.add_file(filename, data)
    return out
