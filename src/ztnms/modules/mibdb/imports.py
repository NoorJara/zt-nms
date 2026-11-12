"""Importing vendor MIBs (ADR-027 D1): files or a ZIP uploaded in the web, or a server folder.

The web only queues a ``mib_import`` row; the ``worker`` compiles it in the background:

1. read the modules (re-keyed by their DEFINITIONS name, see ``sources``);
2. store/replace their text in ``mib_source`` (the installation's copy, never shipped);
3. compile what is new or changed, plus every stored module that was waiting for a dependency;
   dependencies come from all stored sources and from the shipped IETF set;
4. record per module: compiled / partial / failed / missing, with the reason.
"""

from __future__ import annotations

import asyncio
import io
import zipfile
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core.logging import get_logger
from ztnms.modules.mibdb.compiler import COMPILED, PARTIAL, ModuleResult, compile_modules
from ztnms.modules.mibdb.models import MibImport, MibSource
from ztnms.modules.mibdb.sources import MibText, SourceError, SourceSet, from_dir, from_zip
from ztnms.modules.mibdb.store import ORIGIN_IMPORTED, builtin_sources_dir, save_results

log = get_logger("ztnms.mibdb.imports")
CHANNEL = "mibdb_import"
REPORT_LIMIT = 3000


class MibdbSettings(BaseSettings):
    """``ZTNMS_MIBDB_*``. ``import_dir`` is the server folder seen inside the containers."""

    model_config = SettingsConfigDict(env_prefix="ZTNMS_MIBDB_", extra="ignore")

    import_dir: str = "/import"
    max_upload_mb: int = Field(default=200, ge=1, le=2048)


class MibImportError(Exception):
    """User-facing problem with an import request."""


# --- queueing (web) ------------------------------------------------------------------------


def _as_zip(files: Iterable[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for n, (name, data) in enumerate(files):
            z.writestr(f"{n:05d}-{PurePosixPath(name).name or 'mib'}", data)
    return buf.getvalue()


async def queue_upload(
    db: AsyncSession, files: list[tuple[str, bytes]], user_id: int | None
) -> MibImport:
    files = [(n, d) for n, d in files if d]
    if not files:
        raise MibImportError("Seleccione al menos un archivo.")
    if len(files) == 1 and files[0][0].lower().endswith(".zip"):
        if not files[0][1].startswith(b"PK"):
            raise MibImportError("El archivo .zip no es un ZIP válido.")
        kind, label, payload = "zip", files[0][0], files[0][1]
    else:
        names = ", ".join(PurePosixPath(n).name for n, _ in files)
        kind, label, payload = "files", f"{len(files)} archivo(s): {names}", _as_zip(files)
    imp = MibImport(kind=kind, label=label[:512], payload=payload, requested_by=user_id)
    imp.status = "pending"
    db.add(imp)
    await db.flush()
    return imp


def safe_folder(root: Path, rel: str) -> Path:
    """``root/rel`` only if it stays inside ``root`` (no '..', no absolute path, no symlink out)."""
    clean = PurePosixPath(rel.strip().strip("/"))
    if not rel.strip() or any(p in ("..", "") for p in clean.parts) or clean.is_absolute():
        raise MibImportError("Carpeta inválida.")
    target = (root / clean).resolve()
    if root.resolve() not in target.parents and target != root.resolve():
        raise MibImportError("Carpeta fuera del directorio de importación.")
    if not target.is_dir():
        raise MibImportError(f"La carpeta no existe en el servidor: {clean}")
    return target


def list_folders(root: Path, depth: int = 2) -> list[str]:
    """Folders under the import root (for the web form), up to ``depth`` levels."""
    if not root.is_dir():
        return []
    out: list[str] = []

    def walk(d: Path, level: int) -> None:
        for child in sorted(d.iterdir()):
            if child.is_dir() and not child.is_symlink() and not child.name.startswith("."):
                out.append(child.relative_to(root).as_posix())
                if level < depth:
                    walk(child, level + 1)

    walk(root, 1)
    return out[:500]


async def queue_folder(db: AsyncSession, root: Path, rel: str, user_id: int | None) -> MibImport:
    safe_folder(root, rel)
    imp = MibImport(kind="folder", label=rel.strip().strip("/")[:512], requested_by=user_id)
    imp.status = "pending"
    db.add(imp)
    await db.flush()
    return imp


# --- processing (worker) -------------------------------------------------------------------


def _read(kind: str, label: str, payload: bytes | None, root: Path) -> SourceSet:
    if kind == "folder":
        return from_dir(safe_folder(root, label))
    if not payload:
        raise MibImportError("La importación no tiene contenido.")
    return from_zip(payload)


async def _store_sources(
    db: AsyncSession, imp_id: int, found: SourceSet
) -> tuple[set[str], set[str]]:
    """Upsert the texts. Returns (changed or new module names, unchanged names)."""
    existing = {
        row.module_name: row
        for row in (
            await db.execute(select(MibSource).where(MibSource.module_name.in_(found.modules)))
        ).scalars()
    }
    changed: set[str] = set()
    unchanged: set[str] = set()
    for name, mib in found.modules.items():
        row = existing.get(name)
        if row is not None and row.sha256 == mib.sha256 and row.status in (COMPILED, PARTIAL):
            unchanged.add(name)
            continue
        if row is None:
            db.add(
                MibSource(
                    module_name=name,
                    filename=mib.filename[:512],
                    sha256=mib.sha256,
                    content=mib.text,
                    import_id=imp_id,
                    status="pending",
                )
            )
        else:
            row.filename, row.sha256, row.content = mib.filename[:512], mib.sha256, mib.text
            row.import_id, row.status, row.error, row.missing = imp_id, "pending", None, []
        changed.add(name)
    await db.flush()
    return changed, unchanged


async def _closure(db: AsyncSession, wanted: set[str]) -> dict[str, MibText]:
    """Texts of ``wanted`` and, transitively, of every stored module they import."""
    out: dict[str, MibText] = {}
    todo = set(wanted)
    while todo:
        rows = (
            await db.execute(
                select(MibSource.module_name, MibSource.filename, MibSource.content).where(
                    MibSource.module_name.in_(todo)
                )
            )
        ).all()
        todo = set()
        for name, filename, content in rows:
            mib = MibText(name, filename, content)
            out[name] = mib
            todo |= {d for d in mib.imports if d not in out}
        todo -= set(out)
    return out


async def _record_results(db: AsyncSession, results: Mapping[str, ModuleResult]) -> None:
    for name, res in results.items():
        await db.execute(
            update(MibSource)
            .where(MibSource.module_name == name)
            .values(status=res.status, error=res.error or None, missing=res.missing)
        )


def _summary(
    found: SourceSet, results: Mapping[str, ModuleResult], unchanged: set[str]
) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for res in results.values():
        counts[res.status] = counts.get(res.status, 0) + 1
    problems = [
        {"module": r.name, "status": r.status, "error": r.error, "missing": r.missing}
        for r in sorted(results.values(), key=lambda r: r.name)
        if r.status not in (COMPILED,)
    ]
    return {
        "files": found.files_seen,
        "modules": len(found.modules),
        "compiled": counts.get(COMPILED, 0),
        "partial": counts.get(PARTIAL, 0),
        "failed": counts.get("failed", 0),
        "missing": counts.get("missing", 0),
        "unchanged": len(unchanged),
        "problems": problems[:REPORT_LIMIT],
        "skipped": [{"file": f, "reason": r} for f, r in found.skipped[:REPORT_LIMIT]],
        "duplicates": [
            {"module": m, "kept": k, "ignored": i} for m, k, i in found.duplicates[:REPORT_LIMIT]
        ],
    }


async def process_import(
    factory: async_sessionmaker[AsyncSession], imp_id: int, settings: MibdbSettings
) -> None:
    async with factory() as db:
        imp = await db.get(MibImport, imp_id)
        if imp is None:
            return
        payload = (
            await db.execute(select(MibImport.payload).where(MibImport.id == imp_id))
        ).scalar_one()
        kind, label = imp.kind, imp.label
    try:
        found = await asyncio.to_thread(_read, kind, label, payload, Path(settings.import_dir))
        async with factory() as db:
            changed, unchanged = await _store_sources(db, imp_id, found)
            # Modules waiting for a dependency are retried only if this import brought one of
            # the modules they miss (or if they were interrupted while pending).
            waiting_rows = (
                await db.execute(
                    select(MibSource.module_name, MibSource.status, MibSource.missing).where(
                        MibSource.status.in_(("missing", "partial", "pending"))
                    )
                )
            ).all()
            arrived = changed | {n.upper() for n in changed}
            waiting = {
                name
                for name, status, missing in waiting_rows
                if status == "pending" or any(m in arrived or m.upper() in arrived for m in missing)
            }
            wanted = changed | (waiting - unchanged)
            sources = await _closure(db, wanted)
            await db.commit()
        log.info("mib_import_compiling", import_id=imp_id, modules=len(wanted))
        results = await asyncio.to_thread(
            compile_modules, sources, wanted, fallback_dirs=[builtin_sources_dir()]
        )
        async with factory() as db:
            await save_results(
                db,
                results.values(),
                origin=ORIGIN_IMPORTED,
                shas={n: m.sha256 for n, m in sources.items()},
            )
            await _record_results(db, results)
            summary = _summary(
                found,
                {
                    n: r
                    for n, r in results.items()
                    if n in found.modules or (n in waiting and r.status == COMPILED)
                },
                unchanged,
            )
            await db.execute(
                update(MibImport)
                .where(MibImport.id == imp_id)
                .values(status="done", finished_at=datetime.now(UTC), summary=summary, payload=None)
            )
            await db.commit()
        log.info(
            "mib_import_done",
            import_id=imp_id,
            **{k: v for k, v in summary.items() if isinstance(v, int)},
        )
    except (SourceError, MibImportError, OSError) as exc:
        await _fail(factory, imp_id, str(exc))
    except Exception as exc:  # never leave an import 'running'
        log.error("mib_import_failed", import_id=imp_id, error=repr(exc)[:300])
        await _fail(factory, imp_id, f"Error interno: {type(exc).__name__}")


async def _fail(factory: async_sessionmaker[AsyncSession], imp_id: int, message: str) -> None:
    async with factory() as db:
        await db.execute(
            update(MibImport)
            .where(MibImport.id == imp_id)
            .values(status="error", error=message[:1000], finished_at=datetime.now(UTC))
        )
        await db.commit()


async def claim_next(factory: async_sessionmaker[AsyncSession]) -> int | None:
    async with factory() as db:
        row = (
            await db.execute(
                text(
                    "UPDATE mib_import SET status = 'running', started_at = now() WHERE id = ("
                    " SELECT id FROM mib_import WHERE status = 'pending' ORDER BY id LIMIT 1"
                    " FOR UPDATE SKIP LOCKED) RETURNING id"
                )
            )
        ).first()
        await db.commit()
        return int(row[0]) if row else None


async def recover_interrupted(factory: async_sessionmaker[AsyncSession]) -> None:
    """At worker start: imports left 'running' by a restart are queued again."""
    async with factory() as db:
        await db.execute(
            update(MibImport).where(MibImport.status == "running").values(status="pending")
        )
        await db.commit()
