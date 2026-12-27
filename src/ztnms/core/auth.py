"""Local users, password hashing (argon2id) and server-side sessions (ARCHITECTURE section 9).

The session cookie carries a random token; only its sha256 is stored. Each session also has a CSRF
token that forms must echo back.
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import AppUser, AuditLog, UserSession
from ztnms.core.roles import UserRole

MIN_PASSWORD_LENGTH = 10
MAX_FAILED_LOGINS = 5
LOCKOUT = timedelta(minutes=5)
SESSION_MAX_AGE = timedelta(days=7)  # absolute limit; idle timeout comes from settings

_hasher = PasswordHasher()  # argon2id with library defaults (RFC 9106 low-memory profile)
# Verified when the username does not exist, so timing does not reveal valid usernames.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


# argon2 takes tens of milliseconds and much memory on purpose: off the event loop, and only a
# few at once, so a burst of sign-ins cannot freeze the web
_HASH_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="argon2")


class AuthError(Exception):
    """User-facing authentication/authorization error (message is safe to show)."""


def now() -> datetime:
    return datetime.now(UTC)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


async def verify_password_async(password_hash: str, password: str) -> bool:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_HASH_POOL, verify_password, password_hash, password)


async def hash_password_async(password: str) -> str:
    return await asyncio.get_running_loop().run_in_executor(_HASH_POOL, hash_password, password)


def check_password_policy(password: str, *, username: str | None = None) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres.")
    if username and password.lower() == username.lower():
        raise AuthError("La contraseña no puede ser igual al usuario.")


def generate_password() -> str:
    return secrets.token_urlsafe(12)  # 16 chars


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


# --- users ------------------------------------------------------------------------------------


async def get_user_by_username(db: AsyncSession, username: str) -> AppUser | None:
    result = await db.execute(select(AppUser).where(AppUser.username == username.strip().lower()))
    return result.scalar_one_or_none()


ADMINS_LOCK = 7_240_001  # advisory lock key: one change of the set of active admins at a time


async def lock_admins(db: AsyncSession) -> None:
    """Serialise «count the active admins, then remove one» until the transaction ends.

    Without it two administrators can each disable the other: both count two admins, both pass,
    and the installation is left with none (the second waits here and then counts one).
    """
    await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": ADMINS_LOCK})


async def count_active_admins(db: AsyncSession) -> int:
    stmt = select(func.count()).where(AppUser.role == UserRole.ADMIN.value, AppUser.active)
    return int((await db.execute(stmt)).scalar_one())


async def create_user(
    db: AsyncSession,
    username: str,
    password: str,
    role: UserRole,
    *,
    must_change_password: bool = True,
) -> AppUser:
    username = username.strip().lower()
    if (
        not username
        or len(username) > 64
        or not username.replace(".", "").replace("-", "").replace("_", "").isalnum()
    ):
        raise AuthError("Usuario inválido: use letras, números, '.', '-' o '_' (máx. 64).")
    check_password_policy(password, username=username)
    if await get_user_by_username(db, username) is not None:
        raise AuthError(f"El usuario {username!r} ya existe.")
    user = AppUser(
        username=username,
        password_hash=await hash_password_async(password),
        role=role.value,
        must_change_password=must_change_password,
    )
    db.add(user)
    await db.flush()
    return user


async def set_password(
    db: AsyncSession, user: AppUser, password: str, *, must_change: bool = False
) -> None:
    check_password_policy(password, username=user.username)
    user.password_hash = await hash_password_async(password)
    user.must_change_password = must_change
    user.failed_logins = 0
    user.locked_until = None
    # Changing a password logs out every session of that user.
    await db.execute(delete(UserSession).where(UserSession.user_id == user.id))


async def update_user(
    db: AsyncSession, user: AppUser, *, role: UserRole | None = None, active: bool | None = None
) -> None:
    """Change role/active flag, refusing to leave the system without an active admin."""
    demoting = role is not None and role is not UserRole.ADMIN and user.role == UserRole.ADMIN
    disabling = active is False and user.active and user.role == UserRole.ADMIN
    if demoting or disabling:
        await lock_admins(db)
    if (demoting or disabling) and user.active and await count_active_admins(db) <= 1:
        raise AuthError("Debe quedar al menos un administrador activo.")
    if role is not None:
        user.role = role.value
    if active is not None:
        user.active = active
        if not active:
            await db.execute(delete(UserSession).where(UserSession.user_id == user.id))


def clean_profile(full_name: str | None, email: str | None) -> tuple[str | None, str | None]:
    """Normalise the optional profile fields; raise :class:`AuthError` on an invalid value."""
    name = " ".join((full_name or "").split()) or None
    mail = (email or "").strip().lower() or None
    if name is not None and len(name) > 120:
        raise AuthError("El nombre es demasiado largo (máximo 120 caracteres).")
    if mail is not None and (
        len(mail) > 254
        or any(c.isspace() for c in mail)
        or mail.count("@") != 1
        or "." not in mail.split("@")[1]
        or mail.startswith("@")
        or mail.endswith(".")
    ):
        raise AuthError("El correo no es válido.")
    return name, mail


def set_profile(user: AppUser, full_name: str | None, email: str | None) -> None:
    user.full_name, user.email = clean_profile(full_name, email)


def is_locked(user: AppUser) -> bool:
    return user.locked_until is not None and user.locked_until > now()


def unlock(user: AppUser) -> None:
    user.failed_logins = 0
    user.locked_until = None


async def revoke_user_sessions(db: AsyncSession, user: AppUser) -> int:
    result = await db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    return int(getattr(result, "rowcount", 0) or 0)


async def user_sessions(db: AsyncSession, user: AppUser) -> list[UserSession]:
    current = now()
    stmt = (
        select(UserSession)
        .where(UserSession.user_id == user.id, UserSession.expires_at > current)
        .order_by(UserSession.last_seen_at.desc())
    )
    return list((await db.execute(stmt)).scalars())


async def has_history(db: AsyncSession, user: AppUser) -> bool:
    """True if the user ever logged in or is in the audit log (then it is only disabled)."""
    if user.last_login_at is not None:
        return True
    stmt = select(func.count()).select_from(AuditLog).where(AuditLog.user_id == user.id)
    return int((await db.execute(stmt)).scalar_one()) > 0


async def delete_user(db: AsyncSession, user: AppUser) -> None:
    """Delete a user that never acted; refuse when it has history or is the last admin."""
    if await has_history(db, user):
        raise AuthError("El usuario tiene historial: desactívelo en lugar de eliminarlo.")
    if user.role == UserRole.ADMIN.value and user.active:
        await lock_admins(db)
        if await count_active_admins(db) <= 1:
            raise AuthError("Debe quedar al menos un administrador activo.")
    await db.delete(user)


async def authenticate(
    db: AsyncSession, username: str, password: str, *, unsuspected: bool = False
) -> AppUser:
    """Return the user or raise :class:`AuthError` with a generic message.

    ``unsuspected``: the caller knows this source has not failed lately. The account lock does not
    apply to it, so failures from elsewhere cannot keep the owner out."""
    generic = AuthError("Usuario o contraseña incorrectos.")
    user = await get_user_by_username(db, username)
    if user is None:
        await verify_password_async(_DUMMY_HASH, password)
        raise generic
    current = now()
    if not unsuspected and user.locked_until is not None and user.locked_until > current:
        raise AuthError("Cuenta bloqueada temporalmente por intentos fallidos. Intente más tarde.")
    if not await verify_password_async(user.password_hash, password):
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILED_LOGINS:
            user.locked_until = current + LOCKOUT
            user.failed_logins = 0
        raise generic
    if not user.active:
        raise generic
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = await hash_password_async(password)
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = current
    return user


# --- sessions ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SessionInfo:
    user: AppUser
    session: UserSession


async def create_session(
    db: AsyncSession, user: AppUser, *, ip: str | None = None, user_agent: str | None = None
) -> tuple[str, UserSession]:
    """Create a session and return ``(cookie_token, session)``. The token is never stored."""
    token = secrets.token_urlsafe(32)
    current = now()
    sess = UserSession(
        token_hash=_token_hash(token),
        csrf_token=secrets.token_urlsafe(32),
        user_id=user.id,
        expires_at=current + SESSION_MAX_AGE,
        last_seen_at=current,
        ip=(ip or "")[:64] or None,
        user_agent=(user_agent or "")[:255] or None,
    )
    db.add(sess)
    await db.flush()
    return token, sess


async def resolve_session(
    db: AsyncSession, token: str | None, *, idle_timeout: timedelta
) -> SessionInfo | None:
    """Validate a cookie token; expired, idle or disabled-user sessions are deleted."""
    if not token or len(token) > 128:
        return None
    stmt = (
        select(UserSession, AppUser)
        .join(AppUser, AppUser.id == UserSession.user_id)
        .where(UserSession.token_hash == _token_hash(token))
    )
    row = (await db.execute(stmt)).first()
    if row is None:
        return None
    sess, user = row
    current = now()
    if sess.expires_at <= current or sess.last_seen_at + idle_timeout <= current or not user.active:
        await db.delete(sess)
        return None
    if current - sess.last_seen_at > timedelta(minutes=1):  # avoid a write on every request
        sess.last_seen_at = current
    return SessionInfo(user=user, session=sess)


async def revoke_session(db: AsyncSession, token: str | None) -> None:
    if token:
        await db.execute(delete(UserSession).where(UserSession.token_hash == _token_hash(token)))


async def purge_expired_sessions(db: AsyncSession, *, idle_timeout: timedelta) -> int:
    current = now()
    result = await db.execute(
        delete(UserSession).where(
            (UserSession.expires_at <= current)
            | (UserSession.last_seen_at <= current - idle_timeout)
        )
    )
    return int(getattr(result, "rowcount", 0) or 0)
