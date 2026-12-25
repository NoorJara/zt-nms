"""User administration (admin only, permission core.users.manage)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select

from ztnms.core import audit, auth
from ztnms.core.logging import get_logger
from ztnms.core.models import AppUser
from ztnms.core.roles import UserRole
from ztnms.i18n import translate_text as _t
from ztnms.web.app import render
from ztnms.web.audit import audit_action, snap_user
from ztnms.web.deps import CSRF, DB, get_state, require_permission

router = APIRouter(prefix="/admin/users")
log = get_logger("ztnms.users")
Manager = Annotated[auth.SessionInfo, Depends(require_permission("core.users.manage"))]


STATES = ("active", "inactive", "locked")

# What each core permission allows, in plain words (the roles table of the users page).
PERMISSION_TEXT: dict[str, str] = {
    "core.users.manage": _t("Administrar usuarios y roles"),
    "core.documents.view": _t("Ver y buscar documentos"),
    "core.documents.upload": _t("Subir documentos"),
    "core.documents.delete": _t("Borrar documentos"),
    "core.inventory.view": _t("Ver nodos, sitios y topología"),
    "core.inventory.edit": _t("Agregar, importar y editar nodos"),
    "core.credentials.manage": _t("Administrar credenciales SNMP"),
    "core.policies.manage": _t("Administrar políticas de recolección"),
    "core.catalog.manage": _t("Elegir qué monitorear del catálogo"),
    "core.monpolicy.manage": _t("Administrar políticas de monitoreo"),
    "core.audit.view": _t("Ver la auditoría"),
    "core.backups.manage": _t("Administrar respaldos"),
}


async def _list(db: DB, *, q: str = "", role: str = "", state: str = "") -> list[AppUser]:
    stmt = select(AppUser).order_by(AppUser.username)
    needle = q.strip().lower()
    if needle:
        like = f"%{needle}%"
        stmt = stmt.where(
            func.lower(AppUser.username).like(like)
            | func.lower(func.coalesce(AppUser.full_name, "")).like(like)
            | func.lower(func.coalesce(AppUser.email, "")).like(like)
        )
    if role in {r.value for r in UserRole}:
        stmt = stmt.where(AppUser.role == role)
    if state == "active":
        stmt = stmt.where(AppUser.active)
    elif state == "inactive":
        stmt = stmt.where(AppUser.active.is_(False))
    elif state == "locked":
        stmt = stmt.where(AppUser.locked_until > auth.now())
    return list((await db.execute(stmt)).scalars())


def _permission_rows(request: Request) -> list[dict[str, Any]]:
    perms = get_state(request).permissions
    rows = []
    for key in sorted(perms):
        minimum = perms[key]
        rows.append(
            {
                "key": key,
                "text": PERMISSION_TEXT.get(key, ""),
                "roles": {r.value: r.at_least(minimum) for r in UserRole},
            }
        )
    return rows


async def _page(
    request: Request,
    db: DB,
    info: auth.SessionInfo,
    *,
    status_code: int = 200,
    **ctx: object,
) -> Response:
    q = request.query_params.get("q", "")
    role = request.query_params.get("role", "")
    state = request.query_params.get("state", "")
    return render(
        request,
        "users.html",
        info,
        users=await _list(db, q=q, role=role, state=state),
        roles=list(UserRole),
        permission_rows=_permission_rows(request),
        min_password=auth.MIN_PASSWORD_LENGTH,
        max_failed=auth.MAX_FAILED_LOGINS,
        lockout_minutes=int(auth.LOCKOUT.total_seconds() // 60),
        filter_q=q,
        filter_role=role,
        filter_state=state if state in STATES else "",
        now=auth.now(),
        status_code=status_code,
        **ctx,
    )


async def _detail(
    request: Request,
    db: DB,
    info: auth.SessionInfo,
    user: AppUser,
    *,
    status_code: int = 200,
    **ctx: object,
) -> Response:
    return render(
        request,
        "user_detail.html",
        info,
        target=user,
        role_label=UserRole(user.role).label,
        roles=list(UserRole),
        sessions=await auth.user_sessions(db, user),
        locked=auth.is_locked(user),
        can_delete=not await auth.has_history(db, user),
        is_self=user.id == info.user.id,
        current_session_id=info.session.id,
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
    full_name: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
) -> Response:
    temp = auth.generate_password()
    try:
        async with db.begin_nested():  # savepoint: errors do not expire loaded objects
            user = await auth.create_user(db, username, temp, role, must_change_password=True)
            auth.set_profile(user, full_name, email)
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
    return await _page(
        request, db, info, message=_t("Usuario %(name)s actualizado.") % {"name": user.username}
    )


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


@router.get("/{user_id}")
async def detail(request: Request, db: DB, info: Manager, user_id: int) -> Response:
    return await _detail(request, db, info, await _get_user(db, user_id))


@router.post("/{user_id}/profile", dependencies=[CSRF])
async def save_profile(
    request: Request,
    db: DB,
    info: Manager,
    user_id: int,
    full_name: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
) -> Response:
    user = await _get_user(db, user_id)
    before = snap_user(user)
    try:
        auth.set_profile(user, full_name, email)
    except auth.AuthError as exc:
        # Nothing was assigned (validation runs first), so there is nothing to roll back.
        return await _detail(request, db, info, user, error=str(exc), status_code=400)
    old, new = audit.changes(before, snap_user(user))
    await audit_action(
        request,
        db,
        "user.update",
        object_type="user",
        object_id=user.id,
        summary=f"Datos de {user.username} actualizados",
        before=old,
        after=new,
    )
    await db.commit()
    return await _detail(request, db, info, user, message=_t("Datos guardados."))


@router.post("/{user_id}/unlock", dependencies=[CSRF])
async def unlock(request: Request, db: DB, info: Manager, user_id: int) -> Response:
    user = await _get_user(db, user_id)
    auth.unlock(user)
    await audit_action(
        request,
        db,
        "user.unlock",
        object_type="user",
        object_id=user.id,
        summary=f"Cuenta de {user.username} desbloqueada",
    )
    await db.commit()
    return await _detail(request, db, info, user, message=_t("Cuenta desbloqueada."))


@router.post("/{user_id}/sessions/revoke", dependencies=[CSRF])
async def revoke_sessions(request: Request, db: DB, info: Manager, user_id: int) -> Response:
    user = await _get_user(db, user_id)
    closed = await auth.revoke_user_sessions(db, user)
    own = user.id == info.user.id
    await audit_action(
        request,
        db,
        "user.sessions_revoked",
        object_type="user",
        object_id=user.id,
        summary=f"Sesiones de {user.username} cerradas ({closed})",
    )
    await db.commit()
    if own:  # the admin closed their own session too: back to the login page
        return RedirectResponse("/login", status_code=303)
    return await _detail(request, db, info, user, message=_t("Sesiones cerradas."))


@router.post("/{user_id}/delete", dependencies=[CSRF])
async def delete(
    request: Request,
    db: DB,
    info: Manager,
    user_id: int,
    confirm: Annotated[bool, Form()] = False,
) -> Response:
    user = await _get_user(db, user_id)
    if user.id == info.user.id:
        return await _detail(
            request, db, info, user, error="No puede eliminarse a sí mismo.", status_code=400
        )
    if not confirm:
        return await _detail(
            request, db, info, user, error="Marque la confirmación para eliminar.", status_code=400
        )
    name, before = user.username, snap_user(user)
    try:
        async with db.begin_nested():
            await auth.delete_user(db, user)
    except auth.AuthError as exc:
        return await _detail(request, db, info, user, error=str(exc), status_code=400)
    await audit_action(
        request,
        db,
        "user.delete",
        object_type="user",
        object_id=user_id,
        summary=f"Usuario {name} eliminado",
        before=before,
    )
    await db.commit()
    return await _page(
        request, db, info, message=_t("Usuario %(name)s eliminado.") % {"name": name}
    )
