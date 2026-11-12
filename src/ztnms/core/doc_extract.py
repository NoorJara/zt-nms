"""Text extraction from uploaded documents, page by page (ARCHITECTURE section 3.3, ADR-027 D3).

Runs in the ``worker`` role (blocking work, called through ``asyncio.to_thread``). Each page keeps
its number so search results can cite "document, page". PDF pages without a text layer are marked
``needs_ocr`` (scanned manuals); the OCR step fills them in.

Formats: PDF (pypdfium2), Word ``.docx`` and OpenDocument ``.odt`` (standard library: zip + XML,
page breaks as written by the editor), HTML and plain text. Other formats are stored only.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import ClassVar
from xml.etree import ElementTree as ET

MAX_PAGES = 5000
MAX_XML_BYTES = 256 * 1024 * 1024
MAX_PAGE_CHARS = 200_000
SECTION_CHARS = 6000  # HTML/text without real pages: cut into sections of about this size
MIN_TEXT_CHARS = 25  # fewer visible characters than this: the PDF page is an image (OCR)

EXTRACTABLE = {".pdf", ".docx", ".odt", ".html", ".htm", ".txt", ".md", ".csv"}

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_TEXT_NS = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_SPACES = re.compile("[ \t\u00a0]+")
_BLANKS = re.compile(r"\n{3,}")


class ExtractionError(Exception):
    """The file could not be read (corrupt, encrypted, too large...)."""


@dataclass
class Page:
    number: int  # 1-based position in the document
    text: str
    label: str | None = None  # printed page label of a PDF ("iv", "12-3"), when it differs
    needs_ocr: bool = False
    ocr: bool = False


def tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = "\n".join(_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    return _BLANKS.sub("\n\n", text).strip()[:MAX_PAGE_CHARS]


def visible_chars(text: str) -> int:
    return sum(1 for ch in text if not ch.isspace())


def extension(filename: str) -> str:
    return PurePosixPath(filename).suffix.lower()


def can_extract(filename: str) -> bool:
    return extension(filename) in EXTRACTABLE


def extract(filename: str, data: bytes) -> list[Page]:
    ext = extension(filename)
    if ext == ".pdf":
        return extract_pdf(data)
    if ext == ".docx":
        return extract_docx(data)
    if ext == ".odt":
        return extract_odt(data)
    if ext in (".html", ".htm"):
        return sections(html_text(_decode(data)))
    if ext in (".txt", ".md", ".csv"):
        text = _decode(data)
        if "\f" in text:  # form feeds are real page breaks (man pages, printed reports)
            return _numbered(text.split("\f"))
        return sections(text)
    raise ExtractionError(f"Formato sin extracción de texto: {ext or 'desconocido'}")


def _numbered(texts: list[str]) -> list[Page]:
    if len(texts) > MAX_PAGES:
        raise ExtractionError(f"El documento tiene más de {MAX_PAGES} páginas.")
    return [Page(i, tidy(t)) for i, t in enumerate(texts, start=1)]


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")  # pragma: no cover - latin-1 decodes anything


def sections(text: str) -> list[Page]:
    """Documents without pages are cut at paragraph boundaries into numbered sections."""
    text = tidy_long(text)
    if not text:
        return [Page(1, "")]
    out: list[str] = []
    current: list[str] = []
    size = 0
    for para in text.split("\n\n"):
        if size and size + len(para) > SECTION_CHARS:
            out.append("\n\n".join(current))
            current, size = [], 0
        current.append(para)
        size += len(para) + 2
    if current:
        out.append("\n\n".join(current))
    return _numbered(out)


def tidy_long(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = "\n".join(_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    return _BLANKS.sub("\n\n", text).strip()


# --- PDF -------------------------------------------------------------------------------------


def extract_pdf(data: bytes) -> list[Page]:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise ExtractionError(f"PDF ilegible o protegido: {exc}") from None
    try:
        count = len(pdf)
        if count > MAX_PAGES:
            raise ExtractionError(f"El PDF tiene {count} páginas (máximo {MAX_PAGES}).")
        pages: list[Page] = []
        for i in range(count):
            page = pdf[i]
            try:
                textpage = page.get_textpage()
                try:
                    text = tidy(textpage.get_text_bounded())
                finally:
                    textpage.close()
            finally:
                page.close()
            label = _page_label(pdf, i)
            pages.append(
                Page(
                    i + 1,
                    text,
                    label=label if label and label != str(i + 1) else None,
                    needs_ocr=visible_chars(text) < MIN_TEXT_CHARS,
                )
            )
        return pages
    finally:
        pdf.close()


def _page_label(pdf: object, index: int) -> str | None:
    try:
        label = pdf.get_page_label(index)  # type: ignore[attr-defined]
    except Exception:  # labels are optional metadata; never fail the extraction for them
        return None
    return str(label).strip()[:32] or None if label else None


# --- Word / OpenDocument ---------------------------------------------------------------------


def _zip_member(data: bytes, name: str) -> bytes:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ExtractionError("El archivo no es un documento Office/OpenDocument válido.") from None
    with archive:
        try:
            info = archive.getinfo(name)
        except KeyError:
            raise ExtractionError(f"Falta {name} dentro del documento.") from None
        if info.file_size > MAX_XML_BYTES:
            raise ExtractionError("El documento es demasiado grande para extraer su texto.")
        with archive.open(info) as fh:
            return fh.read(MAX_XML_BYTES + 1)


def _parse_xml(raw: bytes) -> ET.Element:
    if b"<!DOCTYPE" in raw[:2048] or b"<!ENTITY" in raw[:65536]:
        raise ExtractionError("El documento contiene declaraciones XML no permitidas.")
    try:
        return ET.fromstring(raw)  # noqa: S314 - DTD/entities rejected above; no network access
    except ET.ParseError as exc:
        raise ExtractionError(f"XML inválido en el documento: {exc}") from None


def extract_docx(data: bytes) -> list[Page]:
    """Pages split at explicit page breaks and at Word's last rendered page breaks."""
    root = _parse_xml(_zip_member(data, "word/document.xml"))
    pages: list[list[str]] = [[]]
    for para in root.iter(f"{_W}p"):
        line: list[str] = []
        for el in para.iter():
            tag = el.tag
            if tag in (f"{_W}lastRenderedPageBreak",) or (
                tag == f"{_W}br" and el.get(f"{_W}type") == "page"
            ):
                if line:
                    pages[-1].append("".join(line))
                    line = []
                if pages[-1]:
                    pages.append([])
            elif tag == f"{_W}t" and el.text:
                line.append(el.text)
            elif tag == f"{_W}tab":
                line.append("\t")
        if line:
            pages[-1].append("".join(line))
    return _numbered(["\n".join(p) for p in pages if p] or [""])


def extract_odt(data: bytes) -> list[Page]:
    root = _parse_xml(_zip_member(data, "content.xml"))
    pages: list[list[str]] = [[]]
    for el in root.iter():
        if el.tag == f"{_TEXT_NS}soft-page-break" and pages[-1]:
            pages.append([])
        elif el.tag in (f"{_TEXT_NS}p", f"{_TEXT_NS}h"):
            text = "".join(el.itertext())
            if text.strip():
                pages[-1].append(text)
    return _numbered(["\n".join(p) for p in pages if p] or [""])


# --- HTML ------------------------------------------------------------------------------------


class _TextOnly(HTMLParser):
    BLOCK: ClassVar[frozenset[str]] = frozenset(
        {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "table",
         "section", "article", "td", "th", "dt", "dd"}
    )  # fmt: skip
    SKIP: ClassVar[frozenset[str]] = frozenset({"script", "style", "noscript", "template", "head"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n\n" if tag.startswith("h") or tag == "p" else "\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_text(html: str) -> str:
    parser = _TextOnly()
    parser.feed(html)
    parser.close()
    return "".join(parser.parts)


def iter_html_files(names: list[str]) -> Iterator[str]:
    """HTML members of a help package, in a stable order (used by the .chm/.hdx evaluation)."""
    yield from sorted(n for n in names if extension(n) in (".htm", ".html"))


# --- language --------------------------------------------------------------------------------

_ES = {"de", "la", "el", "que", "los", "las", "en", "para", "con", "por", "una", "del", "se",
       "configuración", "interfaz", "puerto", "como", "este", "esta"}  # fmt: skip
_EN = {"the", "of", "and", "to", "is", "in", "for", "this", "that", "with", "on", "are", "be",
       "configuration", "interface", "port", "you", "if", "as"}  # fmt: skip
_WORD = re.compile(r"[a-záéíóúñü]+")


def guess_language(text: str) -> str:
    """'es', 'en' or 'simple' (unknown) from function words: enough to choose the search config."""
    words = _WORD.findall(text[:200_000].lower())
    es = sum(w in _ES for w in words)
    en = sum(w in _EN for w in words)
    if max(es, en) < 8:
        return "simple"
    return "es" if es > en else "en"
