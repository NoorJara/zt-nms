"""Web: documents (upload, list, download with same sha256, delete, permissions, limits)."""

import hashlib
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user
from ztnms.core.config import Settings
from ztnms.core.modules import LoadedModules
from ztnms.core.roles import UserRole


@pytest.fixture
def small_settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"docs_max_mb": 1})


@pytest.fixture
def client(small_settings: Settings) -> Iterator[TestClient]:
    with client_for(small_settings, LoadedModules(())) as c:
        yield c
    cleanup(small_settings)


def _upload(client: TestClient, token: str, name: str, content: bytes, title: str = "") -> object:
    return client.post(
        "/documents",
        data={"csrf_token": token, "title": title or f"{PREFIX}{name}", "tags": "lab, prueba"},
        files={"file": (name, content, "application/octet-stream")},
    )


def test_operator_uploads_downloads_and_deletes(
    client: TestClient, small_settings: Settings
) -> None:
    token = login(client, make_user(small_settings, UserRole.OPERATOR))
    content = b"%PDF-1.7\n" + hashlib.sha256(token.encode()).digest() * 100
    r = _upload(client, token, "manual ñ.pdf", content)
    assert r.status_code == 200, r.text  # type: ignore[attr-defined]
    page = client.get("/documents").text
    doc_id = int(re.search(r"/documents/(\d+)/download", page).group(1))  # type: ignore[union-attr]

    dl = client.get(f"/documents/{doc_id}/download")
    assert dl.status_code == 200
    assert hashlib.sha256(dl.content).hexdigest() == hashlib.sha256(content).hexdigest()
    assert dl.headers["content-disposition"].startswith("attachment;")
    assert "manual%20%C3%B1.pdf" in dl.headers["content-disposition"]

    # Same content again is rejected as duplicate.
    assert "ya existe" in _upload(client, token, "otra.pdf", content).text  # type: ignore[attr-defined]

    assert client.post(f"/documents/{doc_id}/delete", data={"csrf_token": token}).status_code == 303
    assert client.get(f"/documents/{doc_id}/download").status_code == 404


def test_viewer_can_read_but_not_upload_or_delete(
    client: TestClient, small_settings: Settings
) -> None:
    op_token = login(client, make_user(small_settings, UserRole.OPERATOR))
    _upload(client, op_token, "leer.txt", f"{op_token} texto".encode())
    page = client.get("/documents").text
    doc_id = int(re.search(r"/documents/(\d+)/download", page).group(1))  # type: ignore[union-attr]
    client.cookies.clear()

    token = login(client, make_user(small_settings, UserRole.VIEWER))
    page = client.get("/documents")
    assert page.status_code == 200
    assert "Subir documento" not in page.text
    assert client.get(f"/documents/{doc_id}/download").status_code == 200
    assert _upload(client, token, "x.txt", b"hola").status_code == 403  # type: ignore[attr-defined]
    assert client.post(f"/documents/{doc_id}/delete", data={"csrf_token": token}).status_code == 403


def test_size_limit_returns_413(client: TestClient, small_settings: Settings) -> None:
    token = login(client, make_user(small_settings, UserRole.OPERATOR))
    r = _upload(client, token, "grande.txt", b"x" * (1024 * 1024 + 1))
    assert r.status_code == 413  # type: ignore[attr-defined]


def test_disallowed_type(client: TestClient, small_settings: Settings) -> None:
    token = login(client, make_user(small_settings, UserRole.OPERATOR))
    r = _upload(client, token, "virus.exe", b"MZ...")
    assert r.status_code == 400  # type: ignore[attr-defined]
    assert "no permitido" in r.text  # type: ignore[attr-defined]


def test_error_page_renders_for_logged_in_user(
    client: TestClient, small_settings: Settings
) -> None:
    name = make_user(small_settings, UserRole.VIEWER)
    login(client, name)
    r = client.get("/documents/999999999/download")
    assert r.status_code == 404
    assert "No encontrado" in r.text
    assert name in r.text
