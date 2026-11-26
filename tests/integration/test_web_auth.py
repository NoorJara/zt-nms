"""Web: login, logout, forced password change, CSRF, headers, module mounting and menus."""

import re
import sys
import types
from collections.abc import Iterator

import pytest
from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from tests.integration.webtools import (
    PASSWORD,
    cleanup,
    client_for,
    csrf_from,
    login,
    make_user,
)
from ztnms.core.config import Settings
from ztnms.core.modules import LoadedModules, MenuEntry, ModuleManifest, load_modules
from ztnms.core.roles import UserRole


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with client_for(settings, LoadedModules(())) as c:
        yield c
    cleanup(settings)


def test_health_endpoints(client: TestClient) -> None:
    assert client.get("/health").json()["status"] == "ok"
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["checks"] == {"database": "ok", "migrations": "ok"}


def test_anonymous_is_redirected_to_login(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 303
    assert r.headers["location"] == "/login?next=/"


def test_security_headers(client: TestClient) -> None:
    r = client.get("/login")
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_login_requires_form_token(client: TestClient, settings: Settings) -> None:
    name = make_user(settings, UserRole.VIEWER)
    r = client.post(
        "/login", data={"username": name, "password": PASSWORD, "login_csrf": "x", "next": "/"}
    )
    assert r.status_code == 400
    assert "expiró" in r.text


def test_wrong_password(client: TestClient, settings: Settings) -> None:
    name = make_user(settings, UserRole.VIEWER)
    page = client.get("/login")
    r = client.post(
        "/login",
        data={
            "username": name,
            "password": "incorrecta-123",
            "login_csrf": csrf_from(page.text),
            "next": "/",
        },
    )
    assert r.status_code == 400
    assert "incorrectos" in r.text
    assert "ztnms_session" not in r.cookies


def test_login_logout_and_cookie_flags(client: TestClient, settings: Settings) -> None:
    name = make_user(settings, UserRole.OPERATOR)
    page = client.get("/login")
    r = client.post(
        "/login",
        data={
            "username": name,
            "password": PASSWORD,
            "login_csrf": csrf_from(page.text),
            "next": "/",
        },
    )
    cookie_header = r.headers["set-cookie"].lower()
    assert "httponly" in cookie_header
    assert "samesite=lax" in cookie_header
    home = client.get("/")
    assert home.status_code == 200
    assert name in home.text
    token = csrf_from(home.text)
    # Logout without CSRF token is refused.
    assert client.post("/logout").status_code == 403
    assert client.post("/logout", data={"csrf_token": token}).status_code == 303
    assert client.get("/").status_code == 303


def test_forced_password_change(client: TestClient, settings: Settings) -> None:
    name = make_user(settings, UserRole.ADMIN, must_change=True)
    page = client.get("/login")
    r = client.post(
        "/login",
        data={
            "username": name,
            "password": PASSWORD,
            "login_csrf": csrf_from(page.text),
            "next": "/",
        },
    )
    assert r.headers["location"] == "/account/password"
    # Every other page sends the user back to the password form.
    assert client.get("/").headers["location"] == "/account/password"
    form = client.get("/account/password")
    token = csrf_from(form.text)
    bad = client.post(
        "/account/password",
        data={
            "csrf_token": token,
            "current_password": PASSWORD,
            "new_password": "corta",
            "confirm_password": "corta",
        },
    )
    assert bad.status_code == 400
    new = "nueva-clave-segura-9"
    ok = client.post(
        "/account/password",
        data={
            "csrf_token": token,
            "current_password": PASSWORD,
            "new_password": new,
            "confirm_password": new,
        },
    )
    assert ok.status_code == 303
    assert client.get("/").status_code == 200


def test_redirect_target_is_sanitized(client: TestClient, settings: Settings) -> None:
    name = make_user(settings, UserRole.VIEWER)
    page = client.get("/login")
    r = client.post(
        "/login",
        data={
            "username": name,
            "password": PASSWORD,
            "login_csrf": csrf_from(page.text),
            "next": "//evil.example",
        },
    )
    assert r.headers["location"] == "/"


# --- module routers and menus -----------------------------------------------------------------


@pytest.fixture
def fake_module() -> Iterator[str]:
    name = "zt_webtest"

    def pages() -> APIRouter:
        r = APIRouter()

        @r.get("/")
        async def index() -> PlainTextResponse:
            return PlainTextResponse("module page")

        return r

    def api() -> APIRouter:
        r = APIRouter()

        @r.get("/ping")
        async def ping() -> dict[str, str]:
            return {"pong": name}

        return r

    manifest = ModuleManifest(
        name=name,
        version="9.9.9",
        description="web test module",
        router=pages,
        api_router=api,
        menu=(MenuEntry("Solo operador", f"/m/{name}/", UserRole.OPERATOR),),
    )
    pkg = types.ModuleType(f"ztnms.modules.{name}")
    pkg.__path__ = []
    mod = types.ModuleType(f"ztnms.modules.{name}.manifest")
    mod.MODULE = manifest  # type: ignore[attr-defined]
    sys.modules[pkg.__name__] = pkg
    sys.modules[mod.__name__] = mod
    yield name
    sys.modules.pop(pkg.__name__)
    sys.modules.pop(mod.__name__)


def test_module_routes_require_login_and_menu_is_role_filtered(
    settings: Settings, fake_module: str
) -> None:
    with client_for(settings, load_modules([fake_module])) as client:
        assert client.get(f"/m/{fake_module}/").status_code == 303
        assert client.get(f"/api/v1/{fake_module}/ping").status_code == 401

        viewer = make_user(settings, UserRole.VIEWER)
        login(client, viewer)
        assert "Solo operador" not in client.get("/").text
        assert client.get(f"/api/v1/{fake_module}/ping").json() == {"pong": fake_module}
        client.cookies.clear()

        op = make_user(settings, UserRole.OPERATOR)
        login(client, op)
        home = client.get("/")
        assert "Solo operador" in home.text
        # the module list with versions is no longer on Inicio (f8b3682); it lives in «Acerca de»
        assert client.get(f"/m/{fake_module}/").text == "module page"
    cleanup(settings)


def test_about_lists_every_loaded_module_with_its_version(settings: Settings) -> None:
    """Inicio no lista versiones de módulos (f8b3682): «Acerca de» es el lugar y debe mostrarlas."""
    mods = load_modules(["about", "snmp", "discovery"])
    with client_for(settings, mods) as client:
        login(client, make_user(settings, UserRole.VIEWER))
        page = client.get("/m/about/")
        assert page.status_code == 200
        for manifest in mods.modules:
            row = re.search(rf"<tr><td>{re.escape(manifest.name)}</td><td>([^<]*)</td>", page.text)
            assert row, f"module {manifest.name} is not listed in «Acerca de»"
            assert row.group(1) == manifest.version
        assert "Historial de versiones" in page.text
    cleanup(settings)
