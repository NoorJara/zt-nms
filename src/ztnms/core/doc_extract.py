"""Text extraction from uploaded documents, page by page (ARCHITECTURE section 3.3, ADR-027 D3).

Runs in the ``worker`` role (blocking work, called through ``asyncio.to_thread``). Each page keeps
its number so search results can cite "document, page". PDF pages without a text layer are marked
``needs_ocr`` (scanned manuals); the OCR step fills them in.

Formats: PDF (pypdfium2), Word ``.docx`` and OpenDocument ``.odt`` (standard library: zip + XML,
page breaks as written by the editor), HTML, plain text and compiled HTML help ``.chm`` (unpacked
with the 7-Zip binary; one section per topic, in table-of-contents order, titled with its TOC
path). Other formats are stored only.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import ClassVar
from xml.etree import ElementTree as ET

MAX_PAGES = 20_000  # the NE40E Feature Description alone has 5672 pages
MAX_XML_BYTES = 256 * 1024 * 1024
MAX_PAGE_CHARS = 200_000
SECTION_CHARS = 6000  # HTML/text without real pages: cut into sections of about this size
MIN_TEXT_CHARS = 25  # fewer visible characters than this: the PDF page is an image (OCR)

EXTRACTABLE = {".pdf", ".docx", ".odt", ".html", ".htm", ".txt", ".md", ".csv", ".chm"}
CHM_TIMEOUT_S = 600
CHM_MAX_TOPICS = 50_000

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
    title: str | None = None  # section title (CHM topic path in the table of contents)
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
    if ext == ".chm":
        return extract_chm(data)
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


# --- compiled HTML help (.chm) -----------------------------------------------------------------


class _Toc(HTMLParser):
    """Table of contents (.hhc sitemap): ordered (title path, local file) entries."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.path: list[str] = []
        self.items: list[tuple[str, str]] = []
        self._obj: dict[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "ul":
            self.depth += 1
        elif tag == "object" and a.get("type", "").lower() == "text/sitemap":
            self._obj = {}
        elif tag == "param" and self._obj is not None:
            self._obj[a.get("name", "").lower()] = a.get("value", "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "ul":
            self.depth = max(0, self.depth - 1)
        elif tag == "object" and self._obj is not None:
            name = " ".join(self._obj.get("name", "").split())
            self.path = [*self.path[: max(0, self.depth - 1)], name]
            local = self._obj.get("local", "")
            if local:
                self.items.append((" \u203a ".join(p for p in self.path if p), local))
            self._obj = None


def _inside(root: Path, rel: str) -> Path | None:
    target = (root / rel.split("#", 1)[0].split("?", 1)[0].replace("\\", "/")).resolve()
    return target if root in target.parents and target.is_file() else None


def chm_topics(root: Path) -> list[tuple[str, Path]]:
    """Topics in table-of-contents order (all HTML files, sorted, when there is no .hhc)."""
    root = root.resolve()
    hhc = next(iter(sorted(root.glob("*.hhc"))), None)
    topics: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    if hhc is not None:
        toc = _Toc()
        toc.feed(hhc.read_bytes().decode("utf-8", "replace"))
        for title, local in toc.items:
            path = _inside(root, local)
            if path is not None and path not in seen:
                seen.add(path)
                topics.append((title, path))
    if not topics:
        for path in sorted(root.rglob("*.htm*")):
            if path.is_file() and not path.is_symlink():
                topics.append((path.stem, path))
    return topics[:CHM_MAX_TOPICS]


def _drop_boilerplate(texts: list[str]) -> list[str]:
    """Remove lines repeated in most topics (copyright, 'Next topic >', navigation)."""
    if len(texts) < 20:
        return texts
    counts: dict[str, int] = {}
    for t in texts:
        for line in set(t.split("\n")):
            if line:
                counts[line] = counts.get(line, 0) + 1
    common = {line for line, n in counts.items() if n > len(texts) // 2}
    return [tidy("\n".join(ln for ln in t.split("\n") if ln not in common)) for t in texts]


def extract_chm(data: bytes) -> list[Page]:
    if not data.startswith(b"ITSF"):
        raise ExtractionError("El archivo no es una ayuda compilada .chm válida.")
    if shutil.which("7z") is None:
        raise ExtractionError("No se puede leer .chm: falta 7-Zip en el servidor.")
    with tempfile.TemporaryDirectory(prefix="ztnms-chm-") as tmp:
        src = Path(tmp) / "doc.chm"
        out = Path(tmp) / "out"
        src.write_bytes(data)
        try:
            done = subprocess.run(  # noqa: S603 - fixed binary and arguments
                ["7z", "x", "-y", "-bd", "-snl-", f"-o{out}", str(src)],  # noqa: S607
                capture_output=True,
                timeout=CHM_TIMEOUT_S,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ExtractionError("La ayuda .chm tardó demasiado en descomprimirse.") from None
        if done.returncode not in (0, 1) or not out.is_dir():  # 1 = warnings
            raise ExtractionError("No se pudo descomprimir la ayuda .chm.")
        topics = chm_topics(out)
        if not topics:
            raise ExtractionError("La ayuda .chm no contiene temas HTML.")
        texts = [tidy(html_text(_decode(path.read_bytes()))) for _title, path in topics]
    texts = _drop_boilerplate(texts)
    return [
        Page(i, text, title=title[:500] or None)
        for i, ((title, _path), text) in enumerate(zip(topics, texts, strict=True), start=1)
    ]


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
