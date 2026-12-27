"""Login, logout, home and own-password pages."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select

from ztnms.core import auth, node_interfaces
from ztnms.core.logging import get_logger
from ztnms.core.models import Alert, AppUser, Node, Site
from ztnms.core.roles import UserRole
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import (
    CSRF,
    DB,
    SESSION_COOKIE,
    CurrentSession,
    client_ip,
    get_state,
    optional_session,
)

router = APIRouter()
log = get_logger("ztnms.auth")
LOGIN_CSRF_COOKIE = "ztnms_login_csrf"
WRONG = "Usuario o contraseña incorrectos."
TOO_MANY = "Demasiados intentos fallidos. Espere unos minutos e intente de nuevo."


def _safe_next(target: str | None) -> str:
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return "/"


@router.get("/login")
async def login_form(
    request: Request,
    info: Annotated[auth.SessionInfo | None, Depends(optional_session)],
    next: str | None = None,
) -> Response:
    if info is not None:
        return RedirectResponse(_safe_next(next), status_code=303)
    token = secrets.token_urlsafe(24)
    response = render(request, "login.html", None, next=_safe_next(next), login_csrf=token)
    _set_cookie(request, response, LOGIN_CSRF_COOKIE, token, max_age=3600)
    return response


@router.post("/login")
async def login_submit(
    request: Request,
    db: DB,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    login_csrf: Annotated[str, Form()],
    next: Annotated[str, Form()] = "/",
) -> Response:
    cookie = request.cookies.get(LOGIN_CSRF_COOKIE, "")
    if not cookie or not secrets.compare_digest(cookie, login_csrf):
        return _login_error(request, "La sesión del formulario expiró. Intente de nuevo.", next)
    guard, source = get_state(request).logins, client_ip(request) or ""
    if guard.blocked(username, source):  # no hashing, no audit entry: it only has to wait
        return _login_error(request, TOO_MANY, next, status_code=429)
    unsuspected = guard.unsuspected(source)
    guard.failed(username, source)
    try:
        user = await auth.authenticate(db, username, password, unsuspected=unsuspected)
    except auth.AuthError as exc:
        if guard.may_audit():
            await audit_action(
                request,
                db,
                "auth.login_failed",
                username=username,
                object_type="user",
                summary=(
                    f"{exc} (origen bloqueado por unos minutos)"
                    if guard.blocked(username, source)
                    else str(exc)
                )[:200],
            )
        await db.commit()  # persist failed-attempt counter / lockout and the audit entry
        log.info("login_failed", username=username[:64], ip=client_ip(request))
        # the same words for a locked account and a wrong password: no list of valid users
        return _login_error(request, WRONG, next)
    guard.succeeded(username, source)
    token, _ = await auth.create_session(
        db, user, ip=client_ip(request), user_agent=request.headers.get("user-agent")
    )
    await audit_action(
        request, db, "auth.login", username=user.username, object_type="user", object_id=user.id
    )
    await db.commit()
    log.info("login_ok", user_id=user.id, ip=client_ip(request))
    target = "/account/password" if user.must_change_password else _safe_next(next)
    state = get_state(request)
    if (
        target == "/"
        and "ai" in state.modules.names
        and state.settings.ai_briefing_on_login
        and state.permissions.get("ai.view") is not None
    ):  # the proactive briefing opens the session; «Continuar a Inicio» is one click
        target = "/m/ai/briefing?login=1"
    response = RedirectResponse(target, status_code=303)
    _set_cookie(request, response, SESSION_COOKIE, token)
    response.delete_cookie(LOGIN_CSRF_COOKIE, path="/")
    return response


@router.post("/logout", dependencies=[CSRF])
async def logout(request: Request, db: DB, info: CurrentSession) -> Response:
    await auth.revoke_session(db, request.cookies.get(SESSION_COOKIE))
    await audit_action(request, db, "auth.logout", object_type="user", object_id=info.user.id)
    await db.commit()
    log.info("logout", user_id=info.user.id)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


async def _panels(request: Request, db: DB, info: CurrentSession) -> dict[str, Any]:
    from ztnms.core import dashboard, site_status

    return {
        "nodes": await dashboard.node_counts(db),
        "sites": await site_status.summary(db),
        "interfaces": await dashboard.interface_counts(db),
        # the interface filter the operator picked (kept across the 30 s refresh of the panels)
        "iffilter": node_interfaces.normalize_filter(request.query_params.get("iffilter"))
        if request.query_params.get("iffilter")
        else "",
        "server": await dashboard.server_info(),
        "poller": await dashboard.poller_health(db),
        "alerts": await dashboard.alert_counts(db),
        "alerting_active": get_state(request).modules.get("alerting") is not None,
        "now": datetime.now(UTC),
    }


async def _failures(request: Request, db: DB, info: CurrentSession) -> dict[str, Any]:
    """The single panel of the home page: its header, the table (open failures or recent activity)
    and the site filter. The selected alarm only sets the context of the chat."""
    from ztnms.core import dashboard

    state = get_state(request)
    role = UserRole(info.user.role)
    needed = state.permissions.get("alerting.view")
    enabled = state.modules.get("alerting") is not None
    allowed = enabled and needed is not None and role.at_least(needed)
    raw_site = request.query_params.get("sitio", "")
    # a site that only holds the NMS's own node is not an operational place
    only_self = (
        select(Node.site_id)
        .group_by(Node.site_id)
        .having(func.count().filter(Node.origin != "internal") == 0)
    )
    sites = (
        await db.execute(
            select(Site.id, Site.name).where(Site.id.not_in(only_self)).order_by(Site.name)
        )
    ).all()
    site_id = next((i for i, _ in sites if str(i) == raw_site), None)
    view = request.query_params.get("ver", "abiertas")
    view = view if view in dashboard.HOME_VIEWS else "abiertas"
    raw_alert = request.query_params.get("falla", "")
    alert = (
        await db.get(Alert, int(raw_alert))
        if allowed and raw_alert.isdigit() and 0 < int(raw_alert) < 2**31
        else None
    )
    alert_id = alert.id if alert is not None else None
    members = (
        select(func.count(), func.count().filter(Node.mon_status == "up"))
        .select_from(Node)
        .where(Node.origin != "internal")
    )
    if site_id:
        members = members.where(Node.site_id == site_id)
    nodes_total, nodes_up = (await db.execute(members)).one()
    open_now = await dashboard.open_failures(db, site_id=site_id) if allowed else None
    rows: list[dict[str, Any]] = []
    if view == "actividad":
        rows = await dashboard.recent_activity(db, site_id=site_id, alerts=allowed)
    elif open_now is not None:
        rows = open_now["rows"]
    site: dict[str, int] = {"sitio": site_id} if site_id else {}
    scope: dict[str, int] = {**site, **({"falla": alert_id} if alert_id else {})}
    site_name = next((name for i, name in sites if i == site_id), None)
    ai_needed = state.permissions.get("ai.view")
    return {
        "view": view,
        "home_views": dashboard.HOME_VIEWS,
        "rows": rows,
        "open_now": open_now,
        "nodes_total": int(nodes_total),
        "nodes_up": int(nodes_up),
        "updated": datetime.now(UTC),
        "failures_enabled": enabled,
        "failures_allowed": allowed,
        "sites_list": sites,
        "site_id": site_id,
        "scope_label": f"sitio {site_name}" if site_name else "toda la red",
        "home_query": urlencode({"ver": view, **scope}),
        "tab_queries": {k: urlencode({"ver": k, **scope}) for k in dashboard.HOME_VIEWS},
        "pick_query": urlencode({"ver": view, **site}),
        "all_alerts": "/m/alerting/?"
        + urlencode({"ventana": "abiertas", **({"sitio_id": site_id} if site_id else {})}),
        "chat_query": urlencode(scope),
        "selected_id": alert_id,
        "view_query": view,
        "ai_home": "ai" in state.modules.names
        and ai_needed is not None
        and role.at_least(ai_needed),
    }


@router.get("/ui/home/failures")
async def home_failures(request: Request, db: DB, info: CurrentSession) -> Response:
    """HTMX fragment, refreshed every 30 s. It never calls the assistant."""
    return render(request, "_home_failures.html", info, **await _failures(request, db, info))


@router.get("/")
async def home(request: Request, db: DB, info: CurrentSession) -> Response:
    state = get_state(request)
    role = UserRole(info.user.role)
    topology_role = state.permissions.get("topology.view")
    return render(
        request,
        "home.html",
        info,
        can_add=state.modules.get("discovery") is not None
        and role.at_least(state.permissions["core.inventory.edit"]),
        can_view_topology=topology_role is not None and role.at_least(topology_role),
        **await _failures(request, db, info),
        **await _panels(request, db, info),
    )


@router.get("/ui/home/panels")
async def home_panels(request: Request, db: DB, info: CurrentSession) -> Response:
    """HTMX fragment, refreshed by the home page every 30 s."""
    return render(request, "_home_panels.html", info, **await _panels(request, db, info))


@router.get("/account/password")
async def password_form(request: Request, info: CurrentSession) -> Response:
    return render(request, "account_password.html", info)


@router.post("/account/password", dependencies=[CSRF])
async def password_submit(
    request: Request,
    db: DB,
    info: CurrentSession,
    current_password: Annotated[str, Form()],
    new_password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
) -> Response:
    # Lock the row and read it again: the hash checked below is the one in the database now, and an
    # administrator's reset cannot complete between the check and the write (A8-02).
    locked = await db.get(AppUser, info.user.id, with_for_update=True, populate_existing=True)
    if locked is None or not locked.active:
        return RedirectResponse("/login", status_code=303)
    user = locked
    error = None
    guard, source = get_state(request).logins, client_ip(request) or ""
    if guard.blocked(user.username, source):
        error = TOO_MANY
    else:
        guard.failed(user.username, source)
        if await auth.verify_password_async(user.password_hash, current_password):
            guard.succeeded(user.username, source)
        else:
            error = "La contraseña actual no es correcta."
    if error is None:
        if new_password != confirm_password:
            error = "Las contraseñas nuevas no coinciden."
        elif new_password == current_password:
            error = "La contraseña nueva debe ser distinta de la actual."
        else:
            try:
                await auth.set_password(db, user, new_password)
            except auth.AuthError as exc:
                error = str(exc)
    if error:
        return render(request, "account_password.html", info, error=error, status_code=400)
    # set_password revoked every session: open a fresh one for this browser.
    token, _ = await auth.create_session(
        db, user, ip=client_ip(request), user_agent=request.headers.get("user-agent")
    )
    await audit_action(
        request,
        db,
        "auth.password_change",
        object_type="user",
        object_id=user.id,
        summary="El usuario cambió su contraseña",
    )
    await db.commit()
    log.info("password_changed", user_id=user.id)
    response = RedirectResponse("/?changed=1", status_code=303)
    _set_cookie(request, response, SESSION_COOKIE, token)
    return response


def _login_error(request: Request, message: str, next_: str, *, status_code: int = 400) -> Response:
    token = secrets.token_urlsafe(24)
    response = render(
        request,
        "login.html",
        None,
        error=message,
        next=_safe_next(next_),
        login_csrf=token,
        status_code=status_code,
    )
    _set_cookie(request, response, LOGIN_CSRF_COOKIE, token, max_age=3600)
    return response


def _set_cookie(
    request: Request, response: Response, name: str, value: str, *, max_age: int | None = None
) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=get_state(request).settings.web_https,
        path="/",
    )
