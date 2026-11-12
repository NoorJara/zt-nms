"""Worker side of documents: extract the text of pending documents page by page (M3).

The web stores the file with ``extract_status = 'pending'`` and notifies channel ``documents``; the
worker claims it, extracts the text in a thread, runs OCR on image-only PDF pages (``doc_ocr``) and
replaces its ``document_page`` rows. A restart never leaves a document 'processing'.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import doc_extract
from ztnms.core.logging import get_logger
from ztnms.core.models import Document, DocumentPage
from ztnms.core.modules import WorkerContext

log = get_logger("ztnms.documents.worker")
CHANNEL = "documents"
EXTRACT_TIMEOUT_S = 3600

# OCR hook: (pdf bytes, pages) -> pages with text filled for needs_ocr pages. Set by doc_ocr.
OcrFn = Callable[[bytes, list[doc_extract.Page]], list[doc_extract.Page]]


def _ocr_hook() -> OcrFn | None:
    from ztnms.core import doc_ocr

    return doc_ocr.ocr_pages if doc_ocr.available() else None


def run_extraction(filename: str, data: bytes, ocr: OcrFn | None) -> list[doc_extract.Page]:
    pages = doc_extract.extract(filename, data)
    needs_ocr = any(p.needs_ocr for p in pages)
    if ocr is not None and needs_ocr and doc_extract.extension(filename) == ".pdf":
        pages = ocr(data, pages)
    return pages


TS_CONFIGS = {"en": "ztnms_english", "es": "ztnms_spanish"}


def ts_config_for(language: str) -> str:
    """PostgreSQL text search configuration for a document language (migration 0007)."""
    return TS_CONFIGS.get(language, "ztnms_simple")


async def claim_next(factory: async_sessionmaker[AsyncSession]) -> int | None:
    async with factory() as db:
        row = (
            await db.execute(
                text(
                    "UPDATE document SET extract_status = 'processing' WHERE id = ("
                    " SELECT id FROM document WHERE extract_status = 'pending' ORDER BY id LIMIT 1"
                    " FOR UPDATE SKIP LOCKED) RETURNING id"
                )
            )
        ).first()
        await db.commit()
        return int(row[0]) if row else None


async def process_document(
    factory: async_sessionmaker[AsyncSession], doc_id: int, *, ocr: OcrFn | None = None
) -> str:
    async with factory() as db:
        found = (
            await db.execute(
                select(Document.filename, Document.content, Document.language).where(
                    Document.id == doc_id
                )
            )
        ).first()
    if found is None:
        return "missing"
    filename, content, language = found
    status, error, pages = "done", None, []
    if not doc_extract.can_extract(filename):
        status, error = "unsupported", "Formato sin extracción de texto (se puede descargar)."
    else:
        try:
            pages = await asyncio.wait_for(
                asyncio.to_thread(run_extraction, filename, content, ocr), EXTRACT_TIMEOUT_S
            )
        except doc_extract.ExtractionError as exc:
            status, error = "error", str(exc)[:1000]
        except TimeoutError:
            status, error = "error", "La extracción superó el tiempo máximo."
        except Exception as exc:  # corrupt files must never stop the worker
            log.warning("document_extract_failed", document_id=doc_id, error=repr(exc)[:300])
            status, error = "error", f"No se pudo leer el documento ({type(exc).__name__})."
    ocr_count = sum(1 for p in pages if p.ocr)
    if status == "done" and ocr_count:
        status = "ocr"
    if status == "done" and pages and all(p.needs_ocr and not p.ocr for p in pages):
        status, error = "error", "El PDF no tiene texto y el OCR no está disponible."
    if language == "auto" and pages:
        language = doc_extract.guess_language("\n".join(p.text for p in pages[:200]))
    async with factory() as db:
        await db.execute(delete(DocumentPage).where(DocumentPage.document_id == doc_id))
        config = ts_config_for(language)
        rows = [
            {"document_id": doc_id, "page_no": p.number, "label": p.label, "title": p.title,
             "text": p.text, "ocr": p.ocr, "ts_config": config}
            for p in pages
        ]  # fmt: skip
        for i in range(0, len(rows), 500):
            await db.execute(insert(DocumentPage), rows[i : i + 500])
        await db.execute(
            update(Document)
            .where(Document.id == doc_id)
            .values(
                extract_status=status,
                extract_error=error,
                pages=len(pages) or None,
                ocr_pages=ocr_count or None,
                extracted_at=datetime.now(UTC),
                language=language,
            )
        )
        await db.commit()
    log.info("document_extracted", document_id=doc_id, status=status, pages=len(pages),
             ocr_pages=ocr_count)  # fmt: skip
    return status


async def recover_interrupted(factory: async_sessionmaker[AsyncSession]) -> None:
    async with factory() as db:
        await db.execute(
            update(Document)
            .where(Document.extract_status == "processing")
            .values(extract_status="pending")
        )
        await db.commit()


async def drain(factory: async_sessionmaker[AsyncSession], *, ocr: OcrFn | None = None) -> int:
    done = 0
    while (doc_id := await claim_next(factory)) is not None:
        await process_document(factory, doc_id, ocr=ocr)
        done += 1
    return done


async def extraction_worker(ctx: WorkerContext) -> None:
    if ctx.db is None or ctx.bus is None:
        raise RuntimeError("document extraction needs the database and the bus")
    ocr = _ocr_hook()
    await recover_interrupted(ctx.db)
    log.info("document_worker_ready", ocr=ocr is not None)
    while True:
        await drain(ctx.db, ocr=ocr)
        async for _wakeup in ctx.bus.wakeups(CHANNEL, interval=60):
            break
