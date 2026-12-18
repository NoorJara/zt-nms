"""Audit 2026-12-18: request ceiling, API docs behind the session, savepoints of the evaluator."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from ztnms.core.config import Settings
from ztnms.web.app import create_app
from ztnms.web.body_limit import ANONYMOUS_MAX


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


def test_without_a_session_a_big_body_is_refused(client: TestClient) -> None:
    big = b"x" * (ANONYMOUS_MAX * 2)
    for path in ("/login", "/documents"):
        assert client.post(path, content=big).status_code == 413, path
    client.cookies.set("ztnms_session", "made-up")
    assert client.post("/documents", content=big).status_code == 413

    def chunks() -> Iterator[bytes]:  # no Content-Length
        yield b"username=a&password="
        for _ in range(40):
            yield b"x" * 4096

    form = {"content-type": "application/x-www-form-urlencoded"}
    assert client.post("/login", content=chunks(), headers=form).status_code == 413


def test_the_api_description_needs_a_session(client: TestClient) -> None:
    for path in ("/api/openapi.json", "/api/docs"):
        assert client.get(path, follow_redirects=False).status_code == 401, path
