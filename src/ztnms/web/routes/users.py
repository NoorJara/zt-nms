"""User administration (admin only, permission core.users.manage)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from sqlalchemy import select

from ztnms.core import audit, auth
from ztnms.core.logging import get_logger
from ztnms.core.models import AppUser
from ztnms.core.roles import UserRole
from ztnms.web.app import render
from ztnms.web.audit import audit_action, snap_user
from ztnms.web.deps import CSRF, DB, require_permission

router = APIRouter(prefix="/admin/users")
log = get_logger("ztnms.users")
Manager = Annotated[auth.SessionInfo, Depends(require_permission("core.users.manage"))]


async def _list(db: DB) -> list[AppUser]:
    return list((await db.execute(select(AppUser).order_by(AppUser.username))).scalars())


async def _page(
    request: Request,
    db: DB,
    info: auth.SessionInfo,
    *,
    status_code: int = 200,
    **ctx: object,
) -> Response:
    return render(
        request,
        "users.html",
        info,
        users=await _list(db),
        roles=list(UserRole),
        status_code=status_code,
        **ctx,
    )


async def _get_user(db: DB, user_id: int) -> AppUser:
    user = await db.get(AppUser, user_id)
    if user is None:
        raise HTTPException(404, "Usuario no encontrado.")
    return user


@router.get("")
async def list_users(request: Request, db: DB, info: Manager) -> Response:
    return await _page(request, db, info)


@router.post("", dependencies=[CSRF])
async def create(
    request: Request,
    db: DB,
    info: Manager,
    username: Annotated[str, Form()],
    role: Annotated[UserRole, Form()],
) -> Response:
    temp = auth.generate_password()
    try:
        async with db.begin_nested():  # savepoint: errors do not expire loaded objects
            user = await auth.create_user(db, username, temp, role, must_change_password=True)
    except auth.AuthError as exc:
        return await _page(request, db, info, error=str(exc), status_code=400)
    await audit_action(
        request,
        db,
        "user.create",
        object_type="user",
        object_id=user.id,
        summary=f"Usuario {user.username} creado con rol {role.value}",
        after=snap_user(user),
    )
    await db.commit()
    log.info("user_created", by=info.user.id, user_id=user.id, role=role.value)
    return await _page(request, db, info, temp_user=user.username, temp_password=temp)


@router.post("/{user_id}", dependencies=[CSRF])
async def update(
    request: Request,
    db: DB,
    info: Manager,
    user_id: int,
    role: Annotated[UserRole, Form()],
    active: Annotated[bool, Form()] = False,
) -> Response:
    user = await _get_user(db, user_id)
    if user.id == info.user.id and (not active or role is not UserRole.ADMIN):
        return await _page(
            request,
            db,
            info,
            error="No puede quitarse su propio rol de admin ni desactivarse.",
            status_code=400,
        )
    before = snap_user(user)
    try:
        async with db.begin_nested():
            await auth.update_user(db, user, role=role, active=active)
    except auth.AuthError as exc:
        return await _page(request, db, info, error=str(exc), status_code=400)
    old, new = audit.changes(before, snap_user(user))
    await audit_action(
        request,
        db,
        "user.update",
        object_type="user",
        object_id=user.id,
        summary=f"Usuario {user.username} actualizado",
        before=old,
        after=new,
    )
    await db.commit()
    log.info("user_updated", by=info.user.id, user_id=user.id, role=role.value, active=active)
    return await _page(request, db, info, message=f"Usuario {user.username} actualizado.")


@router.post("/{user_id}/reset-password", dependencies=[CSRF])
async def reset_password(request: Request, db: DB, info: Manager, user_id: int) -> Response:
    user = await _get_user(db, user_id)
    temp = auth.generate_password()
    await auth.set_password(db, user, temp, must_change=True)
    await audit_action(
        request,
        db,
        "user.reset_password",
        object_type="user",
        object_id=user.id,
        summary=f"Contraseña temporal generada para {user.username}",
    )
    await db.commit()
    log.info("user_password_reset", by=info.user.id, user_id=user.id)
    return await _page(request, db, info, temp_user=user.username, temp_password=temp)
