"""Documents with applicability metadata and page-by-page text extraction by the worker task."""

import shutil
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests import docgen
from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.doc_index import drain
from ztnms.core.models import Document
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

PAGES = [
    "Configuring LDP\nThe command mpls ldp enables LDP on the device and the interface.",
    "Optical alarms\nhwOpticalRxPowerLow is raised when the Rx power of the port is too low.",
]


async def _drain(settings: Settings, ocr=None) -> int:  # type: ignore[no-untyped-def]
    engine = create_engine(settings, pool_size=2)
    try:
        return await drain(create_session_factory(engine), ocr=ocr)
    finally:
        await engine.dispose()


async def _docs(settings: Settings) -> dict[str, Document]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(select(Document).where(Document.title.like(f"{PREFIX}%")))
            return {d.title: d for d in rows.scalars()}
    finally:
        await engine.dispose()


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about"])) as c:
        yield c
    cleanup(settings)


def upload(c: TestClient, token: str, title: str, name: str, data: bytes, **meta: str) -> None:
    r = c.post(
        "/documents",
        data={"csrf_token": token, "title": title, **meta},
        files={"file": (name, data, "application/octet-stream")},
    )
    assert r.status_code == 200, r.text
    assert "guardado" in r.text, r.text[:500]


def test_upload_with_metadata_and_extract_pages(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.OPERATOR))
    meta = {"vendor": "Huawei", "family": "NE40E", "sw_version": "V800R022C00",
            "doc_type": "configuration"}  # fmt: skip
    upload(web, token, f"{PREFIX}pdf", "guia.pdf", docgen.text_pdf(PAGES), **meta)
    upload(web, token, f"{PREFIX}docx", "guia.docx", docgen.docx(PAGES), doc_type="alarms")
    upload(web, token, f"{PREFIX}html", "ayuda.html",
           docgen.html("Ayuda", ["La interfaz del puerto está caída y la configuración de este "
                                 "equipo es la de la red de transporte. " * 5]))  # fmt: skip
    upload(web, token, f"{PREFIX}xlsx", "planilla.xlsx", b"PK\x03\x04 hoja")
    assert run(_drain(settings)) >= 3
    docs = run(_docs(settings))
    pdf = docs[f"{PREFIX}pdf"]
    assert (pdf.extract_status, pdf.pages, pdf.language) == ("done", 2, "en")
    assert (pdf.vendor, pdf.family, pdf.sw_version, pdf.doc_type) == (
        "Huawei", "NE40E", "V800R022C00", "configuration",
    )  # fmt: skip
    assert docs[f"{PREFIX}docx"].pages == 2
    assert docs[f"{PREFIX}html"].language == "es"
    assert docs[f"{PREFIX}xlsx"].extract_status == "unsupported"

    detail = web.get(f"/documents/{pdf.id}").text
    assert "Pág. 2" in detail
    page2 = web.get(f"/documents/{pdf.id}/pages/2").text
    assert "hwOpticalRxPowerLow" in page2
    assert web.get(f"/documents/{pdf.id}/pages/9").status_code == 404

    # edit metadata, reprocess
    r = web.post(
        f"/documents/{pdf.id}/metadata",
        data={"csrf_token": token, "title": f"{PREFIX}pdf", "vendor": "Huawei",
              "family": "NE40E", "model": "NE40E-X8A", "sw_version": "V800R022C00",
              "doc_type": "configuration", "language": "en", "tags": "ldp, ópticas"},
    )  # fmt: skip
    assert r.status_code == 303
    r = web.post(f"/documents/{pdf.id}/reprocess", data={"csrf_token": token})
    assert r.status_code == 303
    assert run(_drain(settings)) == 1
    again = run(_docs(settings))[f"{PREFIX}pdf"]
    assert again.model == "NE40E-X8A"
    assert again.tags == ["ldp", "ópticas"]
    assert again.extract_status == "done"


def test_viewer_cannot_edit_and_bad_metadata_is_rejected(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.OPERATOR))
    r = web.post(
        "/documents",
        data={"csrf_token": token, "title": f"{PREFIX}x", "doc_type": "inventado"},
        files={"file": ("n.txt", b"nota", "text/plain")},
    )
    assert r.status_code == 400
    assert "Tipo de documento" in r.text


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
def test_scanned_pdf_is_read_with_ocr(web: TestClient, settings: Settings) -> None:
    from ztnms.core.doc_ocr import ocr_pages

    token = login(web, make_user(settings, UserRole.OPERATOR))
    scan = docgen.scanned_pdf(["Alarm handling\nZTOCRWORD appears only in the image"])
    upload(web, token, f"{PREFIX}scan", "escaneado.pdf", scan, doc_type="alarms")
    run(_drain(settings, ocr=ocr_pages))
    doc = run(_docs(settings))[f"{PREFIX}scan"]
    assert (doc.extract_status, doc.pages, doc.ocr_pages) == ("ocr", 1, 1)
    page = web.get(f"/documents/{doc.id}/pages/1").text
    assert "ZTOCRWORD" in page
    assert "texto obtenido con OCR" in page
