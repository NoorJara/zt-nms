"""Request dependencies: database session, current user, role/permission checks, CSRF."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import auth
from ztnms.core.roles import UserRole
from ztnms.web.state import WebState

SESSION_COOKIE = "ztnms_session"
CSRF_FIELD = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"


@dataclass(frozen=True, slots=True)
class Viewer:
    """Immutable snapshot of the logged-in user for templates (never an ORM object)."""

    user_id: int
    username: str
    role: UserRole
    must_change_password: bool
    csrf_token: str


class LoginRequiredError(Exception):
    """Raised for unauthenticated requests; HTML gets a redirect, API gets 401."""


class PasswordChangeRequiredError(Exception):
    """The user must change the password before doing anything else."""


def get_state(request: Request) -> WebState:
    state: WebState = request.app.state.zt
    return state


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    async with get_state(request).session_factory() as session:
        try:
            yield session
        except BaseException:
            await session.rollback()
            raise


DB = Annotated[AsyncSession, Depends(get_db)]


async def optional_session(request: Request, db: DB) -> auth.SessionInfo | None:
    cached: auth.SessionInfo | None = getattr(request.state, "session_info", None)
    if cached is not None:
        return cached
    st = get_state(request)
    info = await auth.resolve_session(
        db,
        request.cookies.get(SESSION_COOKIE),
        idle_timeout=timedelta(minutes=st.settings.session_idle_min),
    )
    await db.commit()  # persist last_seen_at / deletion of expired sessions
    request.state.session_info = info
    request.state.viewer = (
        Viewer(
            user_id=info.user.id,
            username=info.user.username,
            role=UserRole(info.user.role),
            must_change_password=info.user.must_change_password,
            csrf_token=info.session.csrf_token,
        )
        if info
        else None
    )
    return info


async def current_session(
    request: Request, info: Annotated[auth.SessionInfo | None, Depends(optional_session)]
) -> auth.SessionInfo:
    if info is None:
        raise LoginRequiredError
    if info.user.must_change_password and request.url.path not in {
        "/account/password",
        "/logout",
    }:
        raise PasswordChangeRequiredError
    return info


CurrentSession = Annotated[auth.SessionInfo, Depends(current_session)]


def require_role(role: UserRole) -> Callable[[auth.SessionInfo], Awaitable[auth.SessionInfo]]:
    async def check(info: CurrentSession) -> auth.SessionInfo:
        if not UserRole(info.user.role).at_least(role):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Permiso insuficiente.")
        return info

    return check


def require_permission(perm: str) -> Callable[..., Awaitable[auth.SessionInfo]]:
    """Check a permission declared by a module manifest (or the core) against the user's role."""

    async def check(request: Request, info: CurrentSession) -> auth.SessionInfo:
        min_role = get_state(request).permissions.get(perm)
        if min_role is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Permiso desconocido: {perm}")
        if not UserRole(info.user.role).at_least(min_role):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Permiso insuficiente.")
        return info

    return check


async def csrf_protect(request: Request, info: CurrentSession) -> None:
    """For state-changing requests: form field or header must match the session CSRF token."""
    sent = request.headers.get(CSRF_HEADER)
    if sent is None:
        form = await request.form()
        value = form.get(CSRF_FIELD)
        sent = value if isinstance(value, str) else None
    if not sent or not secrets.compare_digest(sent, info.session.csrf_token):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Token CSRF inválido. Recargue la página.")


Admin = Depends(require_role(UserRole.ADMIN))
Operator = Depends(require_role(UserRole.OPERATOR))
CSRF = Depends(csrf_protect)
