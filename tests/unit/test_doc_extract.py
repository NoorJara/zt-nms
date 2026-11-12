"""Page-by-page text extraction of the formats searched in M3 (PDF, .docx, .odt, HTML, text)."""

import pytest

from tests import docgen
from ztnms.core.doc_extract import ExtractionError, extract, guess_language, sections

PAGES = [
    "Configuring LDP\nThe command mpls ldp enables LDP globally.",
    "Optical module alarms\nhwOpticalRxPowerLow is raised when Rx power is below threshold.",
    "Troubleshooting BGP VPNv4\nCheck the peer state with display bgp vpnv4 all peer.",
]


def test_pdf_text_layer_per_page() -> None:
    pages = extract("manual.pdf", docgen.text_pdf(PAGES))
    assert [p.number for p in pages] == [1, 2, 3]
    assert "mpls ldp" in pages[0].text
    assert "hwOpticalRxPowerLow" in pages[1].text
    assert not any(p.needs_ocr for p in pages)


def test_scanned_pdf_pages_need_ocr() -> None:
    pages = extract("scan.pdf", docgen.scanned_pdf(PAGES[:2]))
    assert len(pages) == 2
    assert all(p.needs_ocr and not p.text for p in pages)


@pytest.mark.parametrize(("name", "maker"), [("guia.docx", docgen.docx), ("guia.odt", docgen.odt)])
def test_office_page_breaks(name: str, maker) -> None:  # type: ignore[no-untyped-def]
    pages = extract(name, maker(PAGES))
    assert len(pages) == 3
    assert "display bgp vpnv4" in pages[2].text
    assert "mpls ldp" not in pages[2].text


def test_html_drops_scripts_and_styles() -> None:
    pages = extract("ayuda.htm", docgen.html("Alarmas", ["Alarma de potencia óptica baja."]))
    text = " ".join(p.text for p in pages)
    assert "potencia óptica" in text
    assert "no-indexar" not in text
    assert "color:red" not in text


def test_long_text_is_cut_in_sections_and_form_feeds_are_pages() -> None:
    long = "\n\n".join(f"Párrafo {i} " + "palabra " * 100 for i in range(60))
    assert len(sections(long)) > 3
    assert [p.number for p in extract("a.txt", b"uno\fdos\ftres")] == [1, 2, 3]


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("roto.pdf", b"%PDF-1.4 not really"),
        ("roto.docx", b"PK\x03\x04garbage"),
        ("x.docx", docgen.docx(["a"]).replace(b"word/document.xml", b"word/other00.xml")),
        ("x.xlsx", b"PK"),
    ],
)
def test_bad_or_unsupported_files_raise(name: str, data: bytes) -> None:
    with pytest.raises(ExtractionError):
        extract(name, data)


def test_xml_entities_are_rejected() -> None:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
            "<d>&b;</d>",
        )
    with pytest.raises(ExtractionError):
        extract("bomb.docx", buf.getvalue())


def test_language_guess() -> None:
    assert guess_language("The interface is down and the port of this router " * 10) == "en"
    assert guess_language("La interfaz de este puerto está caída y la configuración " * 10) == "es"
    assert guess_language("1234 5678") == "simple"
