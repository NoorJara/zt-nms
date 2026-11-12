"""M3 done-criterion: a PDF with text, a scanned PDF (OCR), a .docx and an HTML become searchable,
and the search returns the right document and page, filtered by vendor / version / type."""

import re
import shutil
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from tests import docgen
from tests.integration.test_documents_text import _docs, _drain, upload
from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.doc_ocr import ocr_pages
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

pytestmark = pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract missing")

FILLER = "This section of the manual describes the device and the interface configuration."
DOCS = {
    # title: (file name, maker, pages, metadata)
    f"{PREFIX}cfg-ne40e": (
        "ne40e-config.pdf",
        docgen.text_pdf,
        [f"Introduction. {FILLER}", f"ZTALPHA LDP sessions and interfaces. {FILLER}"],
        {"vendor": "Huawei", "family": "NE40E", "sw_version": "V800R022C00",
         "doc_type": "configuration"},
    ),
    f"{PREFIX}alarms-scan": (
        "alarms-scanned.pdf",
        docgen.scanned_pdf,
        ["Alarm reference", "ZTBRAVO optical power alarm"],
        {"vendor": "Huawei", "family": "NE40E", "sw_version": "V800R021C10",
         "doc_type": "alarms"},
    ),
    f"{PREFIX}cisco-docx": (
        "asr920.docx",
        docgen.docx,
        [f"Overview. {FILLER}", f"ZTCHARLIE LDP sessions on the interfaces. {FILLER}"],
        {"vendor": "Cisco", "family": "ASR920", "sw_version": "17.6", "doc_type": "configuration"},
    ),
}  # fmt: skip
HTML_TITLE = f"{PREFIX}runbook-html"


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
        token = login(c, make_user(settings, UserRole.OPERATOR))
        for title, (name, maker, pages, meta) in DOCS.items():
            upload(c, token, title, name, maker(pages), **meta)
        upload(
            c, token, HTML_TITLE, "runbook.html",
            docgen.html("Procedimiento", [
                "Revisar la configuración del puerto ZTDELTA y las sesiones LDP de las interfaces "
                "de este equipo cuando la alarma esté activa en la red.",
                "<script>alert('xss')</script> no debe ejecutarse en los resultados.",
            ]),
            vendor="Huawei", family="NE40E", doc_type="runbook",
        )  # fmt: skip
        run(_drain(settings, ocr=ocr_pages))
        yield c
    cleanup(settings)


def results(c: TestClient, **params: str) -> list[tuple[str, int]]:
    page = c.get("/documents/search", params=params)
    assert page.status_code == 200, page.text
    return [
        (title, int(n))
        for title, n in re.findall(
            r'<a href="/documents/\d+/pages/(?:\d+)\?q=[^"]*">([^<]+?) —\s*(?:pág\.|sección) (\d+)',
            page.text,
        )
    ]


def test_each_format_is_found_at_the_right_page(web: TestClient, settings: Settings) -> None:
    docs = run(_docs(settings))
    assert {d.extract_status for d in docs.values()} <= {"done", "ocr"}
    assert docs[f"{PREFIX}alarms-scan"].extract_status == "ocr"
    assert results(web, q="ZTALPHA") == [(f"{PREFIX}cfg-ne40e", 2)]
    assert results(web, q="ZTBRAVO") == [(f"{PREFIX}alarms-scan", 2)]  # only via OCR
    assert results(web, q="ZTCHARLIE") == [(f"{PREFIX}cisco-docx", 2)]
    assert results(web, q="ZTDELTA") == [(HTML_TITLE, 1)]


def test_filters_by_vendor_version_and_type(web: TestClient) -> None:
    everyone = {t for t, _ in results(web, q="LDP sessions")}
    assert {f"{PREFIX}cfg-ne40e", f"{PREFIX}cisco-docx"} <= everyone
    assert {t for t, _ in results(web, q="LDP sessions", vendor="huawei")} == {f"{PREFIX}cfg-ne40e"}
    assert {t for t, _ in results(web, q="LDP sessions", vendor="Cisco")} == {f"{PREFIX}cisco-docx"}
    assert results(web, q="ZTALPHA", sw_version="V800R022") == [(f"{PREFIX}cfg-ne40e", 2)]
    assert results(web, q="ZTALPHA", sw_version="V800R021") == []
    assert results(web, q="ZTBRAVO", doc_type="alarms") == [(f"{PREFIX}alarms-scan", 2)]
    assert results(web, q="ZTBRAVO", doc_type="configuration") == []


def test_accents_stemming_phrases_and_escaping(web: TestClient) -> None:
    assert results(web, q="configuracion ZTDELTA") == [(HTML_TITLE, 1)]  # no accent typed
    assert (f"{PREFIX}cfg-ne40e", 2) in results(web, q="ZTALPHA interface")  # stemming
    assert results(web, q='"optical power" ZTBRAVO') == [(f"{PREFIX}alarms-scan", 2)]
    assert results(web, q="ZTALPHA -LDP") == []
    page = web.get("/documents/search", params={"q": "xss ejecutarse"}).text
    assert results(web, q="xss ejecutarse") == [(HTML_TITLE, 1)]  # words inside <...> indexed
    assert "<script>alert" not in page
    assert "\u2039script\u203aalert" in page  # shown, never executed
    assert "<mark>" in page


def test_page_view_highlight_pdf_view_and_node_link(web: TestClient, settings: Settings) -> None:
    docs = run(_docs(settings))
    pdf = docs[f"{PREFIX}cfg-ne40e"]
    page = web.get(f"/documents/{pdf.id}/pages/2", params={"q": "ZTALPHA"}).text
    assert "<mark>ZTALPHA</mark>" in page
    view = web.get(f"/documents/{pdf.id}/view")
    assert view.status_code == 200
    assert view.headers["content-type"] == "application/pdf"
    assert view.headers["content-disposition"] == "inline"
    assert web.get(f"/documents/{docs[HTML_TITLE].id}/view").status_code == 404
    listed = web.get("/documents/search", params={"vendor": "Huawei", "family": "NE40E"}).text
    assert "Documentos que aplican" in listed
    assert f"{PREFIX}cfg-ne40e" in listed
    assert f"{PREFIX}cisco-docx" not in listed
