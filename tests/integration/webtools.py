"""Helpers for web integration tests (FastAPI TestClient against the dev database)."""

from __future__ import annotations

import asyncio
import re
import secrets
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi.testclient import TestClient
from sqlalchemy import delete

from ztnms.core import auth
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AppUser, Document
from ztnms.core.modules import LoadedModules
from ztnms.core.roles import UserRole
from ztnms.web.app import create_app

PREFIX = "tw_"
PASSWORD = "clave-de-prueba-123"
_CSRF_RE = re.compile(r'name="(?:csrf_token|login_csrf)" value="([^"]+)"')


def run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(coro)


async def _create_user(
    settings: Settings, username: str, role: UserRole, must_change: bool
) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await auth.create_user(db, username, PASSWORD, role, must_change_password=must_change)
            await db.commit()
    finally:
        await engine.dispose()


async def _cleanup(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(Document).where(Document.title.like(f"{PREFIX}%")))
            await db.execute(delete(AppUser).where(AppUser.username.like(f"{PREFIX}%")))
            await db.commit()
    finally:
        await engine.dispose()


def new_username(tag: str) -> str:
    return f"{PREFIX}{tag}_{secrets.token_hex(3)}"


def make_user(
    settings: Settings, role: UserRole, *, must_change: bool = False, tag: str = ""
) -> str:
    name = new_username(tag or role.value)
    run(_create_user(settings, name, role, must_change))
    return name


def cleanup(settings: Settings) -> None:
    run(_cleanup(settings))


@contextmanager
def client_for(settings: Settings, modules: LoadedModules) -> Iterator[TestClient]:
    app = create_app(settings, modules)
    with TestClient(app, base_url="http://testserver", follow_redirects=False) as client:
        yield client


def csrf_from(html: str) -> str:
    match = _CSRF_RE.search(html)
    assert match, "no CSRF token in page"
    return match.group(1)


def login(client: TestClient, username: str, password: str = PASSWORD) -> str:
    """Log in and return the session CSRF token (from the next page)."""
    page = client.get("/login")
    r = client.post(
        "/login",
        data={
            "username": username,
            "password": password,
            "login_csrf": csrf_from(page.text),
            "next": "/",
        },
    )
    assert r.status_code == 303, r.text
    landing = client.get(r.headers["location"])
    assert landing.status_code == 200, landing.text
    return csrf_from(landing.text)
