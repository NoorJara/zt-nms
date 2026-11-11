"""Uploaded documents stored in the database (ARCHITECTURE sections 3.3 and 6.7).

Documents are not indexed yet; the AI module (M11) processes them later (``indexed_at``).
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import Document

# extension -> canonical content type
ALLOWED_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".html": "text/html",
    ".htm": "text/html",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
}
_TEXT = {".txt", ".md", ".csv", ".html", ".htm"}
_ZIP = {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"}
_OLE = {".doc", ".xls", ".ppt"}


class DocumentError(Exception):
    """User-facing validation error."""


@dataclass(frozen=True, slots=True)
class ValidatedFile:
    filename: str
    content_type: str
    sha256: str


def safe_filename(name: str) -> str:
    """Strip any path, control characters and odd unicode; keep a readable name."""
    base = PureWindowsPath(PurePosixPath(name).name).name
    base = unicodedata.normalize("NFC", base)
    base = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"/\\|?*').strip(" .")
    return base[:255] or "documento"


def validate(filename: str, content: bytes, *, max_bytes: int) -> ValidatedFile:
    name = safe_filename(filename)
    ext = PurePosixPath(name).suffix.lower()
    if ext not in ALLOWED_TYPES:
        allowed = ", ".join(sorted(ALLOWED_TYPES))
        raise DocumentError(
            f"Tipo de archivo no permitido ({ext or 'sin extensión'}). Permitidos: {allowed}."
        )
    if not content:
        raise DocumentError("El archivo está vacío.")
    if len(content) > max_bytes:
        raise DocumentError(f"El archivo supera el máximo de {max_bytes // (1024 * 1024)} MB.")
    # Content must match the extension (cheap magic-number checks).
    if ext == ".pdf" and not content.startswith(b"%PDF-"):
        raise DocumentError("El contenido no es un PDF válido.")
    if ext in _ZIP and not content.startswith(b"PK\x03\x04"):
        raise DocumentError("El contenido no corresponde a un documento Office/OpenDocument.")
    if ext in _OLE and not content.startswith(b"\xd0\xcf\x11\xe0"):
        raise DocumentError("El contenido no corresponde a un documento Office antiguo.")
    if ext in _TEXT:
        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            try:
                content.decode("latin-1")
            except UnicodeDecodeError:  # pragma: no cover - latin-1 decodes any byte string
                raise DocumentError(
                    "El archivo de texto no tiene una codificación válida."
                ) from None
    return ValidatedFile(name, ALLOWED_TYPES[ext], hashlib.sha256(content).hexdigest())


def normalize_tags(raw: str) -> list[str]:
    tags: dict[str, None] = {}
    for part in raw.split(","):
        tag = part.strip().lower()[:40]
        if tag:
            tags[tag] = None
    return list(tags)[:20]


async def store(
    db: AsyncSession,
    *,
    filename: str,
    content: bytes,
    title: str,
    tags: str,
    uploaded_by: int | None,
    max_bytes: int,
) -> Document:
    checked = validate(filename, content, max_bytes=max_bytes)
    existing = (
        await db.execute(
            select(Document.id, Document.title).where(Document.sha256 == checked.sha256)
        )
    ).first()
    if existing is not None:
        raise DocumentError(f"Ese archivo ya existe como «{existing.title}».")
    doc = Document(
        title=(title.strip() or checked.filename)[:200],
        filename=checked.filename,
        content_type=checked.content_type,
        size_bytes=len(content),
        sha256=checked.sha256,
        content=content,
        tags=normalize_tags(tags),
        uploaded_by=uploaded_by,
    )
    db.add(doc)
    await db.flush()
    return doc


async def list_documents(db: AsyncSession) -> list[Document]:
    stmt = select(Document).order_by(Document.uploaded_at.desc())
    return list((await db.execute(stmt)).scalars())


async def get_content(db: AsyncSession, doc_id: int) -> tuple[Document, bytes] | None:
    doc = await db.get(Document, doc_id)
    if doc is None:
        return None
    content = (await db.execute(select(Document.content).where(Document.id == doc_id))).scalar_one()
    return doc, content
