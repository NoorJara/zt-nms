"""pysmi JSON -> rows of mib_module / mib_object / mib_notification, and the shipped IETF set.

The shipped standard modules (``mibs/ietf``) are compiled while building the image into a snapshot
(``ietf-compiled.json``) and loaded by ``ztnms migrate`` (the module's ``post_migrate`` hook) only
when the snapshot changed. Modules imported by an installation are never replaced by the shipped
ones.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import delete, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core.logging import get_logger
from ztnms.core.models import AppSetting
from ztnms.modules.mibdb.compiler import COMPILED, PARTIAL, ModuleResult, compile_modules
from ztnms.modules.mibdb.models import MibModule, MibNotification, MibObject
from ztnms.modules.mibdb.sources import from_dir

log = get_logger("ztnms.mibdb")

ORIGIN_BUILTIN = "builtin"
ORIGIN_IMPORTED = "imported"
GENERATION_KEY = "mibdb.generation"
BUILTIN_DIGEST_KEY = "mibdb.builtin_digest"
SNAPSHOT_NAME = "ietf-compiled.json"
SMI_BASE_TYPES = frozenset(
    {
        "INTEGER", "Integer32", "Unsigned32", "Counter32", "Counter64", "Gauge32", "TimeTicks",
        "OCTET STRING", "OBJECT IDENTIFIER", "IpAddress", "Opaque", "Bits", "BITS",
        "Counter", "Gauge", "NetworkAddress",
    }
)  # fmt: skip
_CHUNK = 1000


# --- JSON -> rows ------------------------------------------------------------


def _enum(syntax: Mapping[str, Any] | None) -> dict[str, int] | None:
    if not syntax:
        return None
    constraints = syntax.get("constraints") or {}
    values = constraints.get("enumeration") or syntax.get("bits")
    return {str(k): int(v) for k, v in values.items()} if isinstance(values, dict) else None


Rows = list[dict[str, Any]]


def convert(module: str, data: Mapping[str, Any]) -> tuple[dict[str, Any], Rows, Rows]:
    """``(module fields, object rows, notification rows)`` for one compiled module."""
    imports = data.get("imports") or {}
    provider = {
        sym: mod
        for mod, syms in imports.items()
        if mod != "class" and isinstance(syms, list)
        for sym in syms
    }
    entries = [v for v in data.values() if isinstance(v, dict) and v.get("class")]
    own_types = {e["name"]: e for e in entries if e.get("class") in ("textualconvention", "type")}
    meta: dict[str, Any] = {"last_updated": None, "organization": None}
    objects: list[dict[str, Any]] = []
    notifications: list[dict[str, Any]] = []
    for e in entries:
        kind = str(e.get("class"))
        name = str(e.get("name") or "")[:128]
        if not name or kind == "imports":
            continue
        if kind == "moduleidentity":
            meta["last_updated"] = str(e.get("lastupdated") or "")[:32] or None
            meta["organization"] = e.get("organization")
        if kind == "notificationtype":
            notifications.append(
                {
                    "name": name,
                    "oid": e["oid"],
                    "objects": [
                        f"{o.get('module')}::{o.get('object')}" for o in e.get("objects", [])
                    ],
                    "description": e.get("description"),
                }
            )
            continue
        if kind in ("textualconvention", "type"):
            syntax = e.get("type") or {}
            base = syntax.get("type")
            objects.append(
                {
                    "name": name,
                    "oid": None,
                    "kind": kind,
                    "syntax_type": base,
                    "base_type": base if base in SMI_BASE_TYPES else None,
                    "syntax_module": module if base in own_types else provider.get(base),
                    "display_hint": (e.get("displayhint") or None),
                    "enum_values": _enum(syntax),
                    "status": e.get("status"),
                    "description": e.get("description"),
                }
            )
            continue
        oid = e.get("oid")
        if not oid:
            continue
        syntax = e.get("syntax") or {}
        stype = syntax.get("type")
        tc = own_types.get(stype) if stype else None
        tc_type = (tc or {}).get("type") or {}
        augment = e.get("augmention")
        indices = [
            {
                "module": i.get("module"),
                "object": i.get("object"),
                "implied": bool(i.get("implied")),
            }
            for i in e.get("indices", [])
        ]
        objects.append(
            {
                "name": name,
                "oid": str(oid),
                "kind": kind,
                "nodetype": e.get("nodetype"),
                "syntax_type": stype,
                "syntax_module": module if tc else provider.get(stype) if stype else None,
                "base_type": stype if stype in SMI_BASE_TYPES else tc_type.get("type"),
                "access": e.get("maxaccess"),
                "units": (str(e["units"])[:64] if e.get("units") else None),
                "status": e.get("status"),
                "display_hint": (tc or {}).get("displayhint"),
                "enum_values": _enum(syntax) or _enum(tc_type),
                "index_cols": indices or None,
                "augments": (
                    f"{augment.get('module')}::{augment.get('object')}" if augment else None
                ),
                "description": e.get("description"),
            }
        )
    return meta, objects, notifications


# --- saving ------------------------------------------------------------------


async def bump_generation(db: AsyncSession) -> None:
    """Tell resolvers in every process that the MIB data changed."""
    await db.execute(
        text(
            "INSERT INTO app_setting (key, value, description, updated_at) "
            "VALUES (:k, '1'::jsonb, 'Versión de la base de MIBs (caché de resolución)', now()) "
            "ON CONFLICT (key) DO UPDATE SET value = to_jsonb(app_setting.value::text::bigint + 1),"
            " updated_at = now()"
        ),
        {"k": GENERATION_KEY},
    )


async def save_results(
    db: AsyncSession,
    results: Iterable[ModuleResult],
    *,
    origin: str,
    shas: Mapping[str, str] | None = None,
) -> int:
    """Replace the given modules (only successful ones). Builtin never replaces imported."""
    saved = 0
    for res in results:
        if res.status not in (COMPILED, PARTIAL) or res.data is None:
            continue
        existing = (
            await db.execute(select(MibModule).where(MibModule.name == res.name))
        ).scalar_one_or_none()
        if existing is not None:
            if origin == ORIGIN_BUILTIN and existing.origin == ORIGIN_IMPORTED:
                continue
            await db.execute(delete(MibModule).where(MibModule.id == existing.id))
        meta, objects, notifications = convert(res.name, res.data)
        module_id = (
            await db.execute(
                insert(MibModule)
                .values(
                    name=res.name,
                    origin=origin,
                    status=res.status,
                    missing=res.missing,
                    source_sha256=(shas or {}).get(res.name),
                    last_updated=meta["last_updated"],
                    organization=meta["organization"],
                    objects=len(objects),
                )
                .returning(MibModule.id)
            )
        ).scalar_one()
        for i in range(0, len(objects), _CHUNK):
            await db.execute(
                insert(MibObject), [{**o, "module_id": module_id} for o in objects[i : i + _CHUNK]]
            )
        for i in range(0, len(notifications), _CHUNK):
            await db.execute(
                insert(MibNotification),
                [{**n, "module_id": module_id} for n in notifications[i : i + _CHUNK]],
            )
        saved += 1
    if saved:
        await bump_generation(db)
    return saved


# --- shipped IETF set --------------------------------------------------------


def mibs_dir() -> Path:
    """ZTNMS_MIBS_DIR, else the repository's mibs/ (development), else the image path."""
    env = os.environ.get("ZTNMS_MIBS_DIR")
    if env:
        return Path(env)
    repo = Path(__file__).resolve().parents[4] / "mibs"
    return repo if repo.is_dir() else Path("/opt/ztnms/mibs")


def builtin_sources_dir() -> Path:
    return mibs_dir() / "ietf"


def builtin_names(directory: Path) -> list[str]:
    lines = (directory / "MODULES").read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]


def builtin_digest(directory: Path) -> str:
    return hashlib.sha256((directory / "SHA256SUMS").read_bytes()).hexdigest()


def compile_builtin(directory: Path) -> dict[str, ModuleResult]:
    found = from_dir(directory)
    names = builtin_names(directory)
    return compile_modules(found.modules, names, fallback_dirs=[directory])


def build_snapshot(directory: Path, out: Path) -> dict[str, int]:
    """Compile the shipped set into ``out`` (done while building the image)."""
    results = compile_builtin(directory)
    payload = {
        "digest": builtin_digest(directory),
        "modules": {
            n: {"status": r.status, "error": r.error, "missing": r.missing, "data": r.data}
            for n, r in results.items()
        },
    }
    out.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    counts: dict[str, int] = {}
    for r in results.values():
        counts[r.status] = counts.get(r.status, 0) + 1
    return counts


def _load_snapshot(directory: Path) -> tuple[str, list[ModuleResult]]:
    snap = directory.parent / SNAPSHOT_NAME
    if snap.is_file():
        payload = json.loads(snap.read_text(encoding="utf-8"))
        results = [
            ModuleResult(n, m["status"], m.get("error", ""), m.get("missing", []), m.get("data"))
            for n, m in payload["modules"].items()
        ]
        return str(payload["digest"]), results
    return builtin_digest(directory), list(compile_builtin(directory).values())


async def load_builtin(
    factory: async_sessionmaker[AsyncSession], _settings: object, *, force: bool = False
) -> int:
    """``post_migrate`` hook: load the shipped modules if they changed since the last load."""
    directory = builtin_sources_dir()
    if not (directory / "MODULES").is_file():
        log.warning("mibdb_builtin_missing", directory=str(directory))
        return 0
    async with factory() as db:
        current = await db.get(AppSetting, BUILTIN_DIGEST_KEY)
        digest, results = _load_snapshot(directory)
        if not force and current is not None and current.value == digest:
            return 0
        saved = await save_results(db, results, origin=ORIGIN_BUILTIN)
        await db.execute(
            text(
                "INSERT INTO app_setting (key, value, description, updated_at) "
                "VALUES (:k, to_jsonb(CAST(:v AS text)), 'Huella del set de MIBs incluido', now()) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"
            ),
            {"k": BUILTIN_DIGEST_KEY, "v": digest},
        )
        await db.commit()
    log.info("mibdb_builtin_loaded", modules=saved, digest=digest[:12])
    return saved


def main(argv: list[str] | None = None) -> int:
    """``python -m ztnms.modules.mibdb.store build <mibs/ietf> <out.json>`` (image build)."""
    import sys

    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 3 or args[0] != "build":
        print(main.__doc__, file=sys.stderr)
        return 2
    counts = build_snapshot(Path(args[1]), Path(args[2]))
    print(json.dumps(counts))
    bad = {k: v for k, v in counts.items() if k not in (COMPILED,)}
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
