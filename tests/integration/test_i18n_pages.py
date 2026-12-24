"""The rendered pages follow the language chosen with the selector (cookie), Spanish by default."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from ztnms.core.config import Settings
from ztnms.web.app import create_app


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


def test_login_page_is_spanish_by_default_and_follows_the_cookie(client: TestClient) -> None:
    page = client.get("/login")
    assert 'lang="es"' in page.text
    assert "<strong>Español</strong>" in page.text
    assert 'href="/ui/language?lang=en&amp;next=/login"' in page.text
    client.cookies.set("ztnms_lang", "en")
    english = client.get("/login")
    assert 'lang="en"' in english.text
    assert "<strong>English</strong>" in english.text


def test_the_browser_preference_is_used_until_the_user_chooses(client: TestClient) -> None:
    page = client.get("/login", headers={"Accept-Language": "en-US,en;q=0.9"})
    assert 'lang="en"' in page.text
    client.cookies.set("ztnms_lang", "es")  # the explicit choice wins over the browser
    page = client.get("/login", headers={"Accept-Language": "en-US,en;q=0.9"})
    assert 'lang="es"' in page.text


def test_a_signed_in_user_keeps_the_language_in_every_browser(settings: Settings) -> None:
    from tests.integration.webtools import cleanup, client_for, login, make_user
    from ztnms.core.modules import load_modules
    from ztnms.core.roles import UserRole

    modules = load_modules(["about"])
    user = make_user(settings, UserRole.OPERATOR, tag="lang")
    try:
        with client_for(settings, modules) as first:
            login(first, user)
            assert 'lang="es"' in first.get("/account/password").text
            chosen = first.get("/ui/language?lang=en&next=/account/password")
            assert chosen.status_code == 303
            assert 'lang="en"' in first.get("/account/password").text
        with client_for(settings, modules) as other:  # another browser: no cookie at all
            login(other, user)
            page = other.get("/account/password")
            assert 'lang="en"' in page.text
            assert "Interface language" in page.text or "Idioma de la interfaz" in page.text
    finally:
        cleanup(settings)
