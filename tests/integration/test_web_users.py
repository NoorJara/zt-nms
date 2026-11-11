"""Web: user administration and role-based access (M1 done criterion)."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from tests.integration.webtools import (
    cleanup,
    client_for,
    csrf_from,
    login,
    make_user,
    new_username,
)
from ztnms.core.config import Settings
from ztnms.core.modules import LoadedModules
from ztnms.core.roles import UserRole

TEMP_RE = re.compile(r'<code class="secret">([^<]+)</code>')


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with client_for(settings, LoadedModules(())) as c:
        yield c
    cleanup(settings)


def _user_id(html: str, username: str) -> int:
    # Only inside the users table row (the username also appears in the top bar).
    match = re.search(rf"<td>{re.escape(username)}\b.*?action=\"/admin/users/(\d+)\"", html, re.S)
    assert match, f"{username} not listed"
    return int(match.group(1))


def test_admin_creates_one_user_per_role_and_they_can_log_in(
    client: TestClient, settings: Settings
) -> None:
    admin = make_user(settings, UserRole.ADMIN)
    token = login(client, admin)
    created: dict[UserRole, tuple[str, str]] = {}
    for role in UserRole:
        name = new_username(f"c{role.value}")
        r = client.post(
            "/admin/users", data={"csrf_token": token, "username": name, "role": role.value}
        )
        assert r.status_code == 200, r.text
        temp = TEMP_RE.search(r.text)
        assert temp, "temporary password not shown"
        created[role] = (name, temp.group(1))
    client.cookies.clear()

    for role, (name, temp) in created.items():
        page = client.get("/login")
        r = client.post(
            "/login",
            data={
                "username": name,
                "password": temp,
                "login_csrf": csrf_from(page.text),
                "next": "/",
            },
        )
        assert r.headers["location"] == "/account/password", role  # forced change
        client.cookies.clear()


@pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.OPERATOR])
def test_non_admins_cannot_manage_users(
    client: TestClient, settings: Settings, role: UserRole
) -> None:
    token = login(client, make_user(settings, role))
    assert "Usuarios" not in client.get("/").text  # not in the menu
    assert client.get("/admin/users").status_code == 403
    r = client.post(
        "/admin/users", data={"csrf_token": token, "username": new_username("x"), "role": "admin"}
    )
    assert r.status_code == 403


def test_csrf_required_for_user_creation(client: TestClient, settings: Settings) -> None:
    login(client, make_user(settings, UserRole.ADMIN))
    r = client.post(
        "/admin/users",
        data={"csrf_token": "wrong", "username": new_username("y"), "role": "viewer"},
    )
    assert r.status_code == 403


def test_admin_cannot_demote_or_disable_self(client: TestClient, settings: Settings) -> None:
    admin = make_user(settings, UserRole.ADMIN)
    token = login(client, admin)
    page = client.get("/admin/users").text
    uid = _user_id(page, admin)
    r = client.post(
        f"/admin/users/{uid}", data={"csrf_token": token, "role": "viewer", "active": "true"}
    )
    assert r.status_code == 400
    assert "propio rol" in r.text


def test_disable_and_reset_password(client: TestClient, settings: Settings) -> None:
    token = login(client, make_user(settings, UserRole.ADMIN))
    victim = make_user(settings, UserRole.OPERATOR)
    uid = _user_id(client.get("/admin/users").text, victim)
    # Disable (checkbox absent = inactive).
    r = client.post(f"/admin/users/{uid}", data={"csrf_token": token, "role": "operator"})
    assert r.status_code == 200
    # Reset password returns a new temporary password shown once.
    r = client.post(f"/admin/users/{uid}/reset-password", data={"csrf_token": token})
    assert TEMP_RE.search(r.text)
    client.cookies.clear()
    page = client.get("/login")
    r = client.post(
        "/login",
        data={
            "username": victim,
            "password": TEMP_RE.search(r.text).group(1),  # type: ignore[union-attr]
            "login_csrf": csrf_from(page.text),
            "next": "/",
        },
    )
    assert r.status_code == 400  # disabled users cannot log in


def test_errors_render_without_breaking_the_session(client: TestClient, settings: Settings) -> None:
    admin = make_user(settings, UserRole.ADMIN)
    token = login(client, admin)
    r = client.post("/admin/users", data={"csrf_token": token, "username": admin, "role": "viewer"})
    assert r.status_code == 400
    assert "ya existe" in r.text
    assert admin in r.text  # page rendered with the current user after the error
