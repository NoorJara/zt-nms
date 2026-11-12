"""Compile MIB modules with pysmi into JSON documents, one report entry per module.

pysmi aborts the whole batch on the first missing dependency unless ``ignoreErrors`` is set, so it
is always set: a broken or incomplete module never stops the others. pysmi only reads local files
here (no HTTP reader is ever configured), so the product never downloads MIBs.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ztnms.modules.mibdb.sources import BUILTIN_MACRO_MODULES, MibText, dedupe_definitions

COMPILED = "compiled"  # compiled, every import found
PARTIAL = "partial"  # compiled, but some imported modules are missing (some types unresolved)
FAILED = "failed"  # syntax error or pysmi error
MISSING_DEPS = "missing"  # not compiled because a dependency is missing or failed


@dataclass
class ModuleResult:
    name: str
    status: str
    error: str = ""
    missing: list[str] = field(default_factory=list)
    data: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)  # automatic fixes applied to the source


def _known_names(dirs: Iterable[Path]) -> set[str]:
    names: set[str] = set()
    for d in dirs:
        if d.is_dir():
            names.update(p.name for p in d.iterdir() if p.is_file())
    return names


def compile_modules(
    sources: Mapping[str, MibText],
    wanted: Iterable[str],
    *,
    fallback_dirs: Iterable[Path] = (),
) -> dict[str, ModuleResult]:
    """Compile ``wanted`` modules. ``sources`` (by module name) and ``fallback_dirs`` (files named
    after their module, e.g. the shipped IETF set) are where dependencies are looked up."""
    from pysmi.codegen import JsonCodeGen
    from pysmi.compiler import MibCompiler
    from pysmi.parser import SmiStarParser
    from pysmi.reader import FileReader
    from pysmi.writer import CallbackWriter

    wanted = sorted(set(wanted))
    fallback = [Path(d) for d in fallback_dirs]
    available = set(sources) | {n.upper() for n in sources} | _known_names(fallback)
    available |= {n.upper() for n in available}
    out: dict[str, str] = {}

    notes: dict[str, list[str]] = {}
    with tempfile.TemporaryDirectory(prefix="ztnms-mib-") as tmp:
        stage = Path(tmp)
        for name, mib in sources.items():
            fixed, renamed = dedupe_definitions(mib.text)
            if renamed:
                notes[name] = [
                    "símbolo definido más de una vez (se usó la primera definición): "
                    + ", ".join(sorted(set(renamed)))
                ]
            (stage / name).write_text(fixed, encoding="utf-8")
        compiler = MibCompiler(
            SmiStarParser(),
            JsonCodeGen(),
            CallbackWriter(lambda mib, data, _ctx: out.__setitem__(mib, data)),
        )
        compiler.add_sources(FileReader(str(stage), recursive=False))
        for d in fallback:
            compiler.add_sources(FileReader(str(d), recursive=False))
        statuses = compiler.compile(*wanted, ignoreErrors=True, genTexts=True) if wanted else {}

    results: dict[str, ModuleResult] = {}
    for name in wanted:
        status = statuses.get(name)
        label = str(status) if status is not None else "unprocessed"
        source = sources.get(name)
        missing = sorted(
            dep
            for dep in (source.imports if source else frozenset())
            if dep not in available and dep.upper() not in available
            and dep not in BUILTIN_MACRO_MODULES
        )  # fmt: skip
        if label == "compiled" and name in out:
            results[name] = ModuleResult(
                name,
                PARTIAL if missing else COMPILED,
                missing=missing,
                data=json.loads(out[name]),
                notes=notes.get(name, []),
            )
        elif label == "failed":
            error = str(getattr(status, "error", "") or "error de compilación")
            results[name] = ModuleResult(
                name, FAILED, error=error[:500], missing=missing, notes=notes.get(name, [])
            )
        elif missing:
            results[name] = ModuleResult(
                name, MISSING_DEPS, error="faltan módulos: " + ", ".join(missing), missing=missing
            )
        else:
            results[name] = ModuleResult(
                name, MISSING_DEPS, error=f"no compilado ({label}): una dependencia falló"
            )
    return results
