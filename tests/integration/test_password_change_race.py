"""A8-02: a self-service password change must not overwrite an administrator's reset that completed
after the current password was checked."""

import asyncio
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.webtools import (
    PASSWORD,
    cleanup,
    client_for,
    csrf_from,
    login,
    make_user,
    run,
)
from ztnms.core import auth
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AppUser
from ztnms.core.modules import LoadedModules
from ztnms.core.roles import UserRole

RESET = "Temporal-Admin-9xz!"
NEW = "Mi-clave-nueva-4471"


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with client_for(settings, LoadedModules(())) as c:
        yield c
    cleanup(settings)


async def _hash_of(settings: Settings, username: str) -> str:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (
                await db.execute(select(AppUser.password_hash).where(AppUser.username == username))
            ).scalar_one()
    finally:
        await engine.dispose()


def test_an_admin_reset_that_completed_during_the_change_is_not_overwritten(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = make_user(settings, UserRole.VIEWER)
    token = login(client, name)
    page = client.get("/account/password")
    csrf = csrf_from(page.text)
    real_verify = auth.verify_password_async
    seen = {"armed": True, "reset_committed": False}

    async def reset_from_another_session() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                user = await auth.get_user_by_username(db, name)
                assert user is not None
                await auth.set_password(db, user, RESET, must_change=True)
                await db.commit()
        finally:
            await engine.dispose()

    async def verify_then_reset(hashed: str, password: str) -> bool:
        ok = await real_verify(hashed, password)
        if seen["armed"]:
            seen["armed"] = False
            try:  # the administrator resets the account right after the check
                await asyncio.wait_for(reset_from_another_session(), 2.0)
                seen["reset_committed"] = True
            except TimeoutError:
                pass  # the reset had to wait for the change in progress: correct behaviour
        return ok

    monkeypatch.setattr(auth, "verify_password_async", verify_then_reset)
    client.post(
        "/account/password",
        data={
            "csrf_token": csrf or token,
            "current_password": PASSWORD,
            "new_password": NEW,
            "confirm_password": NEW,
        },
    )
    monkeypatch.setattr(auth, "verify_password_async", real_verify)
    final = run(_hash_of(settings, name))
    if seen["reset_committed"]:
        assert run(real_verify(final, RESET)), "the administrator's reset was silently overwritten"
