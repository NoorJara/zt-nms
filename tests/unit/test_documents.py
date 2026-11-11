import pytest

from ztnms.core.documents import DocumentError, normalize_tags, safe_filename, validate

MB = 1024 * 1024


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd.txt", "passwd.txt"),
        ("C:\\Users\\x\\manual.pdf", "manual.pdf"),
        ("ma\x00nual<1>.pdf", "manual1.pdf"),
        ("...", "documento"),
    ],
)
def test_safe_filename(raw: str, expected: str) -> None:
    assert safe_filename(raw) == expected


def test_valid_pdf_and_text() -> None:
    assert validate("a.pdf", b"%PDF-1.7 ...", max_bytes=MB).content_type == "application/pdf"
    assert validate("notas.md", "# título ñ".encode(), max_bytes=MB).content_type == "text/markdown"


@pytest.mark.parametrize(
    ("name", "content", "msg"),
    [
        ("x.exe", b"MZ", "no permitido"),
        ("x", b"abc", "sin extensión"),
        ("a.pdf", b"", "vacío"),
        ("a.pdf", b"<html>", "PDF válido"),
        ("a.docx", b"%PDF-", "Office/OpenDocument"),
        ("a.doc", b"PK\x03\x04", "Office antiguo"),
    ],
)
def test_rejections(name: str, content: bytes, msg: str) -> None:
    with pytest.raises(DocumentError, match=msg):
        validate(name, content, max_bytes=MB)


def test_size_limit() -> None:
    with pytest.raises(DocumentError, match="máximo"):
        validate("a.txt", b"x" * (MB + 1), max_bytes=MB)


def test_tags() -> None:
    assert normalize_tags(" Huawei, runbook,,HUAWEI ") == ["huawei", "runbook"]
