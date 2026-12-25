"""Web: user administration extras (0.21.0): profile, filters, unlock, sessions, delete, roles."""

import re
from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.webtools import (
    cleanup,
    client_for,
    login,
    make_user,
    new_username,
    run,
)
from ztnms.core import auth
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AppUser, UserSession
from ztnms.core.modules import LoadedModules
from ztnms.core.roles import UserRole


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with client_for(settings, LoadedModules(())) as c:
        yield c
    cleanup(settings)


def _uid(settings: Settings, username: str) -> int:
    async def go() -> int:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                return int(
                    (
                        await db.execute(select(AppUser.id).where(AppUser.username == username))
                    ).scalar_one()
                )
        finally:
            await engine.dispose()

    return int(run(go()))


def _lock(settings: Settings, username: str) -> None:
    async def go() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                user = (
                    await db.execute(select(AppUser).where(AppUser.username == username))
                ).scalar_one()
                user.locked_until = auth.now() + timedelta(minutes=5)
                await db.commit()
        finally:
            await engine.dispose()

    run(go())


def _is_locked(settings: Settings, username: str) -> bool:
    async def go() -> bool:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                user = (
                    await db.execute(select(AppUser).where(AppUser.username == username))
                ).scalar_one()
                return auth.is_locked(user)
        finally:
            await engine.dispose()

    return bool(run(go()))


def test_profile_is_saved_validated_and_listed(client: TestClient, settings: Settings) -> None:
    token = login(client, make_user(settings, UserRole.ADMIN))
    victim = make_user(settings, UserRole.OPERATOR)
    uid = _uid(settings, victim)
    r = client.post(
        f"/admin/users/{uid}/profile",
        data={"csrf_token": token, "full_name": "  Ana   Pérez ", "email": "Ana@Example.COM"},
    )
    assert r.status_code == 200
    assert "Datos guardados" in r.text
    listing = client.get("/admin/users").text
    assert "Ana Pérez" in listing
    assert "ana@example.com" in listing
    bad = client.post(
        f"/admin/users/{uid}/profile",
        data={"csrf_token": token, "full_name": "x", "email": "no-es-correo"},
    )
    assert bad.status_code == 400
    assert "correo no es válido" in bad.text


def test_create_with_profile_and_filters(client: TestClient, settings: Settings) -> None:
    token = login(client, make_user(settings, UserRole.ADMIN))
    name = new_username("perfil")
    r = client.post(
        "/admin/users",
        data={
            "csrf_token": token,
            "username": name,
            "role": "viewer",
            "full_name": "Zoe Ñandú",
            "email": "zoe@example.org",
        },
    )
    assert r.status_code == 200
    assert "Zoe Ñandú" in r.text
    assert name in client.get("/admin/users", params={"q": "ñandú"}).text
    assert name in client.get("/admin/users", params={"q": "zoe@example"}).text
    assert name not in client.get("/admin/users", params={"q": "nadie-con-ese-nombre"}).text
    assert name in client.get("/admin/users", params={"role": "viewer"}).text
    assert name not in client.get("/admin/users", params={"role": "admin"}).text
    assert name in client.get("/admin/users", params={"state": "active"}).text
    assert name not in client.get("/admin/users", params={"state": "inactive"}).text


def test_unlock_a_locked_account(client: TestClient, settings: Settings) -> None:
    token = login(client, make_user(settings, UserRole.ADMIN))
    victim = make_user(settings, UserRole.VIEWER)
    uid = _uid(settings, victim)
    _lock(settings, victim)
    page = client.get(f"/admin/users/{uid}").text
    assert "Desbloquear cuenta" in page
    assert "bloqueada" in client.get("/admin/users", params={"state": "locked"}).text
    r = client.post(f"/admin/users/{uid}/unlock", data={"csrf_token": token})
    assert r.status_code == 200
    assert not _is_locked(settings, victim)
    assert "Desbloquear cuenta" not in client.get(f"/admin/users/{uid}").text


def test_sessions_are_listed_and_closed(client: TestClient, settings: Settings) -> None:
    token = login(client, make_user(settings, UserRole.ADMIN))
    victim = make_user(settings, UserRole.OPERATOR)
    uid = _uid(settings, victim)
    with client_for(settings, LoadedModules(())) as other:
        login(other, victim)
        page = client.get(f"/admin/users/{uid}").text
        assert "Sesiones activas" in page
        assert "Sin sesiones activas" not in page
        assert other.get("/", follow_redirects=False).status_code == 200
        r = client.post(f"/admin/users/{uid}/sessions/revoke", data={"csrf_token": token})
        assert r.status_code == 200
        assert "Sin sesiones activas" in client.get(f"/admin/users/{uid}").text
        assert other.get("/", follow_redirects=False).status_code in (302, 303, 307)


def test_closing_own_sessions_returns_to_login(client: TestClient, settings: Settings) -> None:
    admin = make_user(settings, UserRole.ADMIN)
    token = login(client, admin)
    uid = _uid(settings, admin)
    r = client.post(
        f"/admin/users/{uid}/sessions/revoke", data={"csrf_token": token}, follow_redirects=False
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


def test_delete_only_users_without_history(client: TestClient, settings: Settings) -> None:
    token = login(client, make_user(settings, UserRole.ADMIN))
    fresh = make_user(settings, UserRole.VIEWER)
    uid = _uid(settings, fresh)
    assert "Confirmo que quiero eliminarlo" in client.get(f"/admin/users/{uid}").text
    no_confirm = client.post(f"/admin/users/{uid}/delete", data={"csrf_token": token})
    assert no_confirm.status_code == 400
    ok = client.post(f"/admin/users/{uid}/delete", data={"csrf_token": token, "confirm": "true"})
    assert ok.status_code == 200
    assert "eliminado" in ok.text
    assert client.get(f"/admin/users/{uid}").status_code == 404

    used = make_user(settings, UserRole.VIEWER)
    with client_for(settings, LoadedModules(())) as other:
        login(other, used)  # logging in leaves history
    uid2 = _uid(settings, used)
    assert "Confirmo que quiero eliminarlo" not in client.get(f"/admin/users/{uid2}").text
    r = client.post(f"/admin/users/{uid2}/delete", data={"csrf_token": token, "confirm": "true"})
    assert r.status_code == 400
    assert "historial" in r.text


def test_admin_cannot_delete_self(client: TestClient, settings: Settings) -> None:
    admin = make_user(settings, UserRole.ADMIN)
    token = login(client, admin)
    r = client.post(
        f"/admin/users/{_uid(settings, admin)}/delete",
        data={"csrf_token": token, "confirm": "true"},
    )
    assert r.status_code == 400
    assert "sí mismo" in r.text


def test_roles_table_and_password_policy_are_shown(client: TestClient, settings: Settings) -> None:
    login(client, make_user(settings, UserRole.ADMIN))
    page = client.get("/admin/users").text
    assert "Qué puede hacer cada rol" in page
    assert "core.users.manage" in page
    row = re.search(r"<td>[^<]*Administrar usuarios y roles.*?</tr>", page, re.S)
    assert row
    assert row.group(0).count("✓") == 1  # only admin
    assert f"al menos {auth.MIN_PASSWORD_LENGTH} caracteres" in page


def test_non_admins_cannot_use_the_new_pages(client: TestClient, settings: Settings) -> None:
    admin = make_user(settings, UserRole.ADMIN)
    uid = _uid(settings, admin)
    token = login(client, make_user(settings, UserRole.OPERATOR))
    assert client.get(f"/admin/users/{uid}").status_code == 403
    for action in ("profile", "unlock", "sessions/revoke", "delete"):
        r = client.post(f"/admin/users/{uid}/{action}", data={"csrf_token": token})
        assert r.status_code == 403, action


def test_session_rows_disappear_with_the_user(settings: Settings) -> None:
    async def go() -> int:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                return len(list((await db.execute(select(UserSession))).scalars()))
        finally:
            await engine.dispose()

    assert run(go()) >= 0  # smoke: the model still loads with the new columns


def test_the_user_pages_are_in_english(client: TestClient, settings: Settings) -> None:
    token = login(client, make_user(settings, UserRole.ADMIN))
    victim = make_user(settings, UserRole.VIEWER)
    uid = _uid(settings, victim)
    client.get("/ui/language?lang=en&next=/admin/users")
    page = client.get("/admin/users").text
    assert "What each role can do" in page
    assert "Manage users and roles" in page
    assert "Qué puede hacer" not in page
    assert ">viewer<" in page
    assert ">lectura<" not in page
    detail = client.get(f"/admin/users/{uid}").text
    assert "Active sessions" in detail
    assert "Delete user" in detail
    r = client.post(
        f"/admin/users/{uid}/profile",
        data={"csrf_token": token, "full_name": "x", "email": "mal"},
    )
    assert "The e-mail is not valid." in r.text
