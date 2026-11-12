"""Offline OCR of PDF pages without a text layer (scanned manuals), with the Tesseract binary.

Each image-only page is rendered by pypdfium2 to a grayscale bitmap (300 dpi), written as a PGM file
under /tmp (tmpfs in the container) and read by ``tesseract`` with the English and Spanish models
shipped in the image. No network access is involved. A page that fails keeps empty text; the others
continue.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from ztnms.core.doc_extract import Page, tidy
from ztnms.core.logging import get_logger

log = get_logger("ztnms.documents.ocr")
DPI = 300
LANGS = os.environ.get("ZTNMS_OCR_LANGS", "eng+spa")
PAGE_TIMEOUT_S = 180
MAX_OCR_PAGES = 2000


def available() -> bool:
    return shutil.which("tesseract") is not None


def _render_pgm(pdf: object, index: int, path: Path) -> None:
    page = pdf[index]  # type: ignore[index]
    try:
        bitmap = page.render(scale=DPI / 72, grayscale=True)
        try:
            width, height, stride = bitmap.width, bitmap.height, bitmap.stride
            buf = memoryview(bitmap.buffer)
            with path.open("wb") as fh:
                fh.write(f"P5\n{width} {height}\n255\n".encode())
                if stride == width:
                    fh.write(buf[: width * height])
                else:
                    for y in range(height):
                        fh.write(buf[y * stride : y * stride + width])
        finally:
            bitmap.close()
    finally:
        page.close()


def _tesseract(image: Path) -> str:
    done = subprocess.run(  # noqa: S603 - fixed binary, arguments built here
        ["tesseract", str(image), "stdout", "-l", LANGS, "--psm", "3"],  # noqa: S607
        capture_output=True,
        timeout=PAGE_TIMEOUT_S,
        check=False,
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
    )
    if done.returncode != 0:
        raise RuntimeError(done.stderr.decode("utf-8", "replace")[-300:])
    return done.stdout.decode("utf-8", "replace")


def ocr_pages(data: bytes, pages: list[Page]) -> list[Page]:
    """Fill in the text of the pages marked ``needs_ocr`` (blocking; runs in a worker thread)."""
    if not available():
        log.warning("ocr_unavailable", reason="tesseract binary not found")
        return pages
    import pypdfium2 as pdfium

    todo = [p for p in pages if p.needs_ocr][:MAX_OCR_PAGES]
    pdf = pdfium.PdfDocument(data)
    try:
        with tempfile.TemporaryDirectory(prefix="ztnms-ocr-") as tmp:
            image = Path(tmp) / "page.pgm"
            for page in todo:
                try:
                    _render_pgm(pdf, page.number - 1, image)
                    page.text = tidy(_tesseract(image))
                    page.ocr = True
                except (subprocess.TimeoutExpired, RuntimeError, OSError) as exc:
                    log.warning("ocr_page_failed", page=page.number, error=str(exc)[:200])
    finally:
        pdf.close()
    return pages
