"""Test documents generated on the fly (no binaries in git): PDF with text, "scanned" PDF (pages
are images, no text layer), .docx, .odt and HTML. Each page carries the words the test asks for."""

from __future__ import annotations

import io
import zipfile
import zlib
from xml.sax.saxutils import escape


def _pdf(objects: list[bytes]) -> bytes:
    """Assemble numbered objects (1..n, object 1 = catalog) into a PDF with a valid xref."""
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for n, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return out.getvalue()


def _stream(data: bytes, extra: str = "") -> bytes:
    return f"<< /Length {len(data)} {extra}>>\nstream\n".encode() + data + b"\nendstream"


def _pdf_text(s: str) -> bytes:
    raw = s.encode("cp1252", "replace")
    return b"(" + raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


def text_pdf(pages: list[str]) -> bytes:
    """A PDF whose pages have a real text layer (Helvetica, WinAnsi)."""
    n = len(pages)
    page_ids = [4 + 2 * i for i in range(n)]
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids ["
        + b" ".join(f"{p} 0 R".encode() for p in page_ids)
        + f"] /Count {n} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for i, text in enumerate(pages):
        lines = text.split("\n")
        content = b"BT /F1 16 Tf 20 TL 60 760 Td " + b" ".join(
            _pdf_text(line) + b" Tj T*" for line in lines
        ) + b" ET"  # fmt: skip
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {page_ids[i] + 1} 0 R >>".encode()
        )
        objects.append(_stream(content))
    return _pdf(objects)


def scanned_pdf(pages: list[str], dpi: int = 200) -> bytes:
    """A PDF whose pages are only images of text (like a scanned manual): no text layer at all."""
    import pypdfium2 as pdfium

    source = pdfium.PdfDocument(text_pdf(pages))
    images: list[tuple[int, int, bytes]] = []
    try:
        for i in range(len(source)):
            page = source[i]
            bitmap = page.render(scale=dpi / 72, grayscale=True)
            width, height, stride = bitmap.width, bitmap.height, bitmap.stride
            buf = bytes(bitmap.buffer)
            rows = b"".join(buf[y * stride : y * stride + width] for y in range(height))
            images.append((width, height, rows))
            bitmap.close()
            page.close()
    finally:
        source.close()
    n = len(images)
    page_ids = [3 + 3 * i for i in range(n)]
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids ["
        + b" ".join(f"{p} 0 R".encode() for p in page_ids)
        + f"] /Count {n} >>".encode(),
    ]
    for i, (w, h, rows) in enumerate(images):
        pid = page_ids[i]
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
            f"<< /XObject << /Im1 {pid + 2} 0 R >> >> /Contents {pid + 1} 0 R >>".encode()
        )
        objects.append(_stream(b"q 612 0 0 792 0 0 cm /Im1 Do Q"))
        objects.append(
            _stream(
                zlib.compress(rows),
                f"/Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /DeviceGray "
                f"/BitsPerComponent 8 /Filter /FlateDecode ",
            )
        )
    return _pdf(objects)


def docx(pages: list[str]) -> bytes:
    """A minimal Word document; pages separated by explicit page breaks."""
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = []
    for i, text in enumerate(pages):
        if i:
            body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        body += [f"<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>" for line in text.split("\n")]
    document = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{w}"><w:body>{"".join(body)}</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            'content-types"><Override PartName="/word/document.xml" ContentType="application/'
            'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        )
        z.writestr("word/document.xml", document)
    return buf.getvalue()


def odt(pages: list[str]) -> bytes:
    t = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
    o = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
    parts = []
    for i, text in enumerate(pages):
        if i:
            parts.append("<text:soft-page-break/>")
        parts += [f"<text:p>{escape(line)}</text:p>" for line in text.split("\n")]
    content = (
        f'<?xml version="1.0" encoding="UTF-8"?><office:document-content xmlns:office="{o}" '
        f'xmlns:text="{t}"><office:body><office:text>{"".join(parts)}</office:text></office:body>'
        f"</office:document-content>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        z.writestr("content.xml", content)
    return buf.getvalue()


def html(title: str, paragraphs: list[str]) -> bytes:
    body = "".join(f"<p>{escape(p)}</p>" for p in paragraphs)
    return (
        f"<!doctype html><html><head><title>{escape(title)}</title>"
        f"<script>var secret='no-indexar';</script><style>p{{color:red}}</style></head>"
        f"<body><h1>{escape(title)}</h1>{body}</body></html>"
    ).encode()
