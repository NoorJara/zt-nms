"""Users and sessions against the real database; every test runs in a rolled-back transaction."""

from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from ztnms.core import auth
from ztnms.core.models import AppUser, UserSession
from ztnms.core.roles import UserRole

IDLE = timedelta(minutes=30)
PW = "una-clave-larga-1"


@pytest.fixture
async def db(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with engine.connect() as conn:
        tx = await conn.begin()
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            await session.close()
            await tx.rollback()


async def test_create_and_authenticate(db: AsyncSession) -> None:
    user = await auth.create_user(db, " Ana.Ops ", PW, UserRole.OPERATOR)
    assert user.username == "ana.ops"
    assert user.must_change_password
    assert (await auth.authenticate(db, "ANA.OPS", PW)).id == user.id


async def test_duplicate_and_invalid_usernames(db: AsyncSession) -> None:
    await auth.create_user(db, "dup", PW, UserRole.VIEWER)
    with pytest.raises(auth.AuthError, match="ya existe"):
        await auth.create_user(db, "dup", PW, UserRole.VIEWER)
    with pytest.raises(auth.AuthError, match="Usuario inválido"):
        await auth.create_user(db, "a b", PW, UserRole.VIEWER)


async def test_wrong_password_and_unknown_user_same_message(db: AsyncSession) -> None:
    await auth.create_user(db, "bob", PW, UserRole.VIEWER)
    with pytest.raises(auth.AuthError) as e1:
        await auth.authenticate(db, "bob", "bad-password-x")
    with pytest.raises(auth.AuthError) as e2:
        await auth.authenticate(db, "nobody", "bad-password-x")
    assert str(e1.value) == str(e2.value)


async def test_lockout_after_failed_attempts(db: AsyncSession) -> None:
    await auth.create_user(db, "carl", PW, UserRole.VIEWER)
    for _ in range(auth.MAX_FAILED_LOGINS):
        with pytest.raises(auth.AuthError):
            await auth.authenticate(db, "carl", "bad-password-x")
    with pytest.raises(auth.AuthError, match="bloqueada"):
        await auth.authenticate(db, "carl", PW)


async def test_disabled_user_cannot_login(db: AsyncSession) -> None:
    await auth.create_user(db, "admin1", PW, UserRole.ADMIN)
    user = await auth.create_user(db, "dave", PW, UserRole.VIEWER)
    await auth.update_user(db, user, active=False)
    with pytest.raises(auth.AuthError):
        await auth.authenticate(db, "dave", PW)


async def test_session_lifecycle(db: AsyncSession) -> None:
    user = await auth.create_user(db, "erin", PW, UserRole.OPERATOR)
    token, sess = await auth.create_session(db, user, ip="10.0.0.1", user_agent="pytest")
    assert sess.token_hash != token
    info = await auth.resolve_session(db, token, idle_timeout=IDLE)
    assert info is not None
    assert info.user.id == user.id
    assert await auth.resolve_session(db, token + "x", idle_timeout=IDLE) is None
    await auth.revoke_session(db, token)
    assert await auth.resolve_session(db, token, idle_timeout=IDLE) is None


async def test_idle_session_expires(db: AsyncSession) -> None:
    user = await auth.create_user(db, "fran", PW, UserRole.VIEWER)
    token, sess = await auth.create_session(db, user)
    await db.execute(
        update(UserSession)
        .where(UserSession.id == sess.id)
        .values(last_seen_at=auth.now() - IDLE - timedelta(seconds=1))
    )
    db.expire_all()
    assert await auth.resolve_session(db, token, idle_timeout=IDLE) is None


async def test_password_change_revokes_sessions(db: AsyncSession) -> None:
    user = await auth.create_user(db, "gina", PW, UserRole.VIEWER)
    token, _ = await auth.create_session(db, user)
    await auth.set_password(db, user, "otra-clave-larga-2")
    assert await auth.resolve_session(db, token, idle_timeout=IDLE) is None
    assert not user.must_change_password


async def test_last_active_admin_is_protected(db: AsyncSession) -> None:
    # Make sure this test's admin is the only active one, whatever the dev DB contains.
    await db.execute(update(AppUser).values(active=False))
    admin = await auth.create_user(db, "root2", PW, UserRole.ADMIN)
    with pytest.raises(auth.AuthError, match="al menos un administrador"):
        await auth.update_user(db, admin, role=UserRole.VIEWER)
    with pytest.raises(auth.AuthError, match="al menos un administrador"):
        await auth.update_user(db, admin, active=False)
    other = await auth.create_user(db, "root3", PW, UserRole.ADMIN)
    await auth.update_user(db, admin, role=UserRole.OPERATOR)
    assert admin.role == UserRole.OPERATOR
    assert other.role == UserRole.ADMIN
