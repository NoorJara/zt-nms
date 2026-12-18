"""Audit 2026-12-18: request ceiling, API docs behind the session, savepoints of the evaluator."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from ztnms.core.config import Settings
from ztnms.web.app import create_app
from ztnms.web.body_limit import ANONYMOUS_MAX
from ztnms.web.login_guard import PAIR_MAX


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


def test_parallel_sign_ins_cannot_slip_past_the_throttle(client: TestClient) -> None:
    client.get("/login")
    token = client.cookies["ztnms_login_csrf"]
    data = {"username": "nobody-here", "password": "x" * 12, "login_csrf": token}

    def attempt(_: int) -> int:
        return client.post("/login", data=data, cookies={"ztnms_login_csrf": token}).status_code

    with ThreadPoolExecutor(max_workers=12) as pool:
        codes = list(pool.map(attempt, range(24)))
    assert codes.count(429) >= 24 - PAIR_MAX


def test_behind_the_proxy_the_caller_cannot_choose_its_address(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"web_https": True}))
    with TestClient(app, base_url="https://testserver") as c:
        c.get("/login")
        token = c.cookies["ztnms_login_csrf"]
        data = {"username": "nobody-here", "password": "x" * 12, "login_csrf": token}
        codes = [
            c.post(
                "/login",
                data=data,
                cookies={"ztnms_login_csrf": token},
                headers={"x-forwarded-for": f"10.9.9.{i}, 192.0.2.7"},  # the first one is made up
            ).status_code
            for i in range(PAIR_MAX + 2)
        ]
    assert codes[-1] == 429


def test_the_api_description_needs_a_session(client: TestClient) -> None:
    for path in ("/api/openapi.json", "/api/docs"):
        assert client.get(path, follow_redirects=False).status_code == 401, path
