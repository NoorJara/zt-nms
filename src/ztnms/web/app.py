"""FastAPI application factory: core pages + routers of the active modules."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import HTTPException
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, FileSystemLoader, PrefixLoader
from sqlalchemy.dialects.postgresql import insert

from ztnms.core.auth import SessionInfo
from ztnms.core.config import Settings, get_settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.logging import get_logger
from ztnms.core.models import ModuleState
from ztnms.core.modules import LoadedModules, load_modules
from ztnms.core.roles import UserRole
from ztnms.web.body_limit import BodyLimit
from ztnms.web.deps import (
    CSRF_FIELD,
    LoginRequiredError,
    PasswordChangeRequiredError,
    Viewer,
    current_session,
    save_user_language,
)
from ztnms.web.state import CORE_PERMISSIONS, WebState

WEB_DIR = Path(__file__).resolve().parent
log = get_logger("ztnms.web")


@dataclass(frozen=True, slots=True)
class NavItem:
    label: str
    path: str
    min_role: UserRole


# Core menu; module entries are appended after these.
CORE_MENU: list[NavItem] = [
    NavItem("Inicio", "/", UserRole.VIEWER),
    NavItem("Nodos", "/inventory/nodes", UserRole.VIEWER),
    NavItem("Mapa", "/inventory/pops/map", UserRole.VIEWER),
    NavItem("Documentos", "/documents", UserRole.VIEWER),
    NavItem("Credenciales", "/inventory/credentials", UserRole.ADMIN),
    NavItem("Cómo recolectar", "/inventory/policies", UserRole.ADMIN),
    NavItem("Qué monitorear", "/policies", UserRole.VIEWER),
    NavItem("Usuarios", "/admin/users", UserRole.ADMIN),
    NavItem("Auditoría", "/admin/audit", UserRole.ADMIN),
    NavItem("Respaldos", "/admin/backups", UserRole.ADMIN),
]


def app_version() -> str:
    """Release version: baked into the image (ZTNMS_IMAGE_VERSION) or the package version."""
    import os

    try:
        package = version("ztnms")
    except PackageNotFoundError:  # pragma: no cover - running from a source tree without install
        package = "0.0.0+unknown"
    baked = os.environ.get("ZTNMS_IMAGE_VERSION")
    if baked == "dev":  # development builds say which release they are built from
        return f"dev ({package})"
    return baked or package


def build_templates(modules: LoadedModules) -> Jinja2Templates:
    module_loaders = {
        m.name: FileSystemLoader(str(m.templates)) for m in modules.modules if m.templates
    }
    templates = Jinja2Templates(
        env=_jinja_env(
            ChoiceLoader(
                [FileSystemLoader(str(WEB_DIR / "templates")), PrefixLoader(module_loaders)]
            )
        )
    )
    return templates


def _jinja_env(loader: Any) -> Any:
    from jinja2 import Environment, select_autoescape

    from ztnms import i18n

    env = Environment(
        loader=loader,
        autoescape=select_autoescape(["html", "xml"]),
        auto_reload=False,
        extensions=["jinja2.ext.i18n"],
        finalize=i18n.finalize,
    )
    env.install_gettext_callables(i18n.gettext, i18n.ngettext, newstyle=True)  # type: ignore[attr-defined]
    i18n.install_jinja(env)
    env.globals["current_language"] = i18n.current_language
    env.globals["language_choices"] = i18n.language_choices
    env.globals["asset_v"] = _asset_version()
    from ztnms.core import expected

    env.globals["expected"] = expected.EXPECTED  # the closed vocabulary of the options table
    return env


def _asset_version() -> str:
    """Short hash of the app CSS/JS: the browser re-fetches them as soon as they change."""
    import hashlib

    digest = hashlib.sha256()
    for rel in (
        "css/app.css",
        "js/topology.js",
        "js/catalog.js",
        "js/pop_map.js",
        "js/nav.js",
        "js/view_refresh.js",
        "js/home_chat.js",
        "js/trap_rule.js",
        "js/cli_console.js",
        "js/credential_picker.js",
    ):
        path = WEB_DIR / "static" / rel
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


# The sidebar groups existing entries. It is a pure presentation map (path -> group):
# no URL changes, modules do not know about it, and an entry nobody mapped (a new module) still
# shows, loose, so it never disappears.
NAV_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Inventario", ("/inventory/nodes", "/inventory/pops", "/inventory/pops/map",
                    "/m/discovery/nodes/new", "/m/discovery/bulk", "/inventory/credentials")),
    ("Monitoreo", ("/inventory/policies", "/policies", "/m/alerting/")),
    ("Transporte", ("/m/topology/", "/m/datasources/")),
    ("IA / ML", ("/m/ai/assistant", "/m/ai/", "/m/ai/briefing", "/documents", "/m/ai/settings")),
    ("Operación", ("/m/validators/", "/m/mibdb/", "/m/cli/", "/events")),
    ("Sistema", ("/m/selfhealth/", "/admin/users", "/admin/audit", "/admin/backups", "/m/about/")),
)  # fmt: skip
NAV_FIRST = ("/",)  # loose, before the groups


def _active_path(items: list[NavItem], path: str) -> str | None:
    """The entry the current page belongs to: the LONGEST matching path (so «POPs» is not lit
    while on «Mapa»)."""
    clean = path.rstrip("/") or "/"

    def belongs(candidate: str) -> bool:
        prefix = candidate.rstrip("/") or "/"
        return clean == prefix or (prefix != "/" and clean.startswith(prefix + "/"))

    # The two credential transports and bulk assignment share the Inventory entry.
    if (belongs("/m/cli/credentials") or belongs("/m/cli/access")) and any(
        i.path == "/inventory/credentials" for i in items
    ):
        return "/inventory/credentials"
    hits = [i.path for i in items if belongs(i.path)]
    return max(hits, key=len) if hits else None


def nav_menu(items: list[NavItem], path: str) -> list[dict[str, Any]]:
    """The menu as the template draws it: loose entries and groups (only the visible ones)."""
    active = _active_path(items, path)
    by_path = {i.path: i for i in items}

    # without the AI module «Documentos» stays where it was, instead of alone in an «IA / ML» group
    with_ai = any(p.startswith("/m/ai/") for p in by_path)
    groups = [
        (label, paths if with_ai else tuple(p for p in paths if p != "/documents"))
        for label, paths in NAV_GROUPS
    ]
    if not with_ai:
        groups = [
            (label, (*paths, "/documents") if label == "Operación" else paths)
            for label, paths in groups
        ]
    renamed = {"/m/selfhealth/": "Salud"}
    if with_ai:
        renamed["/documents"] = "Documentos (RAG)"

    def leaf(i: NavItem) -> dict[str, Any]:
        return {
            "label": renamed.get(i.path, i.label),
            "path": i.path,
            "active": i.path == active,
        }

    out: list[dict[str, Any]] = [leaf(by_path[p]) for p in NAV_FIRST if p in by_path]
    used = set(NAV_FIRST)
    for label, paths in groups:
        children = [leaf(by_path[p]) for p in paths if p in by_path]
        used |= set(paths)
        if children:  # a group with nothing visible for this role is not drawn
            out.append({"label": label, "children": children,
                        "active": any(c["active"] for c in children)})  # fmt: skip
    out += [leaf(i) for i in items if i.path not in used]  # unmapped (new module): still shown
    return out


def nav_for(state: WebState, role: UserRole) -> list[NavItem]:
    items = [i for i in CORE_MENU if role.at_least(i.min_role)]
    items += [
        NavItem(entry.label, entry.path, entry.min_role)
        for _, entry in state.modules.menu
        if role.at_least(entry.min_role)
    ]
    return items


def render(
    request: Request,
    template: str,
    info: SessionInfo | None = None,
    *,
    status_code: int = 200,
    **context: Any,
) -> Response:
    """Render a page. User data comes from the request's immutable :class:`Viewer` snapshot."""
    state: WebState = request.app.state.zt
    viewer: Viewer | None = getattr(request.state, "viewer", None) if info is not None else None

    def allows(permission: str) -> bool:
        minimum = state.permissions.get(permission)
        return viewer is not None and minimum is not None and viewer.role.at_least(minimum)

    ctx = {
        "can_manage_snmp": allows("core.credentials.manage"),
        "can_manage_cli": "cli" in state.modules.names and allows("cli.manage"),
        "can_assign_credentials": allows("core.inventory.edit"),
        "request": request,
        "user": viewer,
        "role": viewer.role if viewer else None,
        "nav": nav_menu(
            nav_for(state, viewer.role),
            "/inventory/credentials"
            if request.url.path.startswith(("/m/cli/credentials", "/m/cli/access"))
            else request.url.path,
        )
        if viewer
        else [],
        "csrf_token": viewer.csrf_token if viewer else "",
        "csrf_field": CSRF_FIELD,
        "version": state.version,
        "modules": state.modules.names,  # core pages show a section only if its module is active
        "path": request.url.path,
        **context,
    }
    return state.templates.TemplateResponse(request, template, ctx, status_code=status_code)


async def _record_module_state(state: WebState) -> None:
    async with state.session_factory() as db:
        for m in state.modules.modules:
            stmt = insert(ModuleState).values(name=m.name, version=m.version)
            stmt = stmt.on_conflict_do_update(
                index_elements=[ModuleState.name],
                set_={"version": m.version, "last_seen_at": stmt.excluded.last_seen_at},
            )
            await db.execute(stmt)
        await db.commit()


def tile_origin(template: str) -> str | None:
    """The origin the browser fetches map tiles from (for the CSP), or None when there is no map
    base layer. A ``{s}`` subdomain template allows all subdomains of the host."""
    from urllib.parse import urlsplit

    url = template.strip()
    if not url:
        return None
    parts = urlsplit(url.replace("{s}", "wildcard"))
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname
    if "wildcard" in host:
        host = "*." + host.split(".", 1)[1] if "." in host else host
    return f"{parts.scheme}://{host}" + (f":{parts.port}" if parts.port else "")


def content_security_policy(tile_url: str = "") -> str:
    """No inline script or style; images only from the app, data: and the map tile host."""
    tiles = tile_origin(tile_url)
    images = "'self' data:" + (f" {tiles}" if tiles else "")
    return (
        f"default-src 'self'; img-src {images}; style-src 'self'; script-src 'self'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    )


def _security_headers(response: Response, csp: str) -> None:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Content-Security-Policy", csp)


def login_return_path(request: Request) -> str:
    """Where to come back to after logging in again.

    A background (HTMX) request asks for a *fragment* (a table, a panel) that is not a page: sending
    the user back to it left them on bare HTML without styles. The page that issued the request
    (``HX-Current-URL``) is the one to return to. Plain requests return to their own path and query.
    """
    from urllib.parse import urlsplit

    if request.headers.get("HX-Request"):
        current = urlsplit(request.headers.get("HX-Current-URL", ""))
        path = current.path if current.path.startswith("/") else "/"
        query = current.query
    else:
        path, query = request.url.path, request.url.query
    if path.startswith(("/ui/", "/static/", "/api/")):
        return "/"
    return path + (f"?{query}" if query else "")


def create_app(settings: Settings | None = None, modules: LoadedModules | None = None) -> FastAPI:
    settings = settings or get_settings()
    modules = modules if modules is not None else load_modules(settings.module_names)
    csp = content_security_policy(settings.map_tile_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        state = WebState(
            settings=settings,
            modules=modules,
            engine=engine,
            session_factory=create_session_factory(engine),
            templates=build_templates(modules),
            version=app_version(),
            permissions={**CORE_PERMISSIONS, **modules.permissions},
        )
        app.state.zt = state
        try:
            await _record_module_state(state)
        except Exception as exc:  # DB may still be migrating; /health/ready reports it
            log.warning("module_state_not_recorded", error=type(exc).__name__)
        log.info("web_started", version=state.version, modules=list(modules.names))
        yield
        await engine.dispose()

    app = FastAPI(
        title="zt-nms",
        version=app_version(),
        lifespan=lifespan,
        docs_url=None,  # served below, behind the session
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(BodyLimit)  # first added: innermost, next to the routes

    @app.get("/api/openapi.json", include_in_schema=False, dependencies=[Depends(current_session)])
    async def openapi_json() -> JSONResponse:
        return JSONResponse(app.openapi())

    @app.get("/api/docs", include_in_schema=False, dependencies=[Depends(current_session)])
    async def api_docs() -> Response:
        return get_swagger_ui_html(openapi_url="/api/openapi.json", title="zt-nms")

    @app.middleware("http")
    async def language_mw(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        from ztnms import i18n

        token = i18n.set_language(
            i18n.negotiate(
                request.cookies.get(i18n.LANGUAGE_COOKIE), request.headers.get("accept-language")
            )
        )
        try:
            return await call_next(request)
        finally:
            i18n.reset_language(token)

    @app.get("/ui/i18n.js", include_in_schema=False)
    async def script_catalog() -> Response:
        import json

        from ztnms import i18n

        body = (
            "window.ztI18n=" + json.dumps(i18n.js_catalog(), ensure_ascii=False) + ";"
            "window.ztT=function(s){return window.ztI18n[s]||s;};"
        )
        return Response(
            body.replace("</", "<\\/"),
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache", "Vary": "Cookie, Accept-Language"},
        )

    @app.get("/ui/language", include_in_schema=False)
    async def choose_language(request: Request, lang: str = "", next: str = "/") -> Response:
        from ztnms import i18n

        response = RedirectResponse(i18n.safe_next(next), status_code=303)
        if lang in i18n.available_languages():
            response.set_cookie(
                i18n.LANGUAGE_COOKIE, lang, max_age=365 * 24 * 3600, samesite="lax", path="/"
            )
            await save_user_language(request, lang)  # a signed-in user keeps it in every browser
        return response

    @app.middleware("http")
    async def headers_mw(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        _security_headers(response, csp)
        return response

    @app.exception_handler(LoginRequiredError)
    async def login_required(request: Request, _exc: LoginRequiredError) -> Response:
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "No autenticado."}, status_code=401)
        target = quote(login_return_path(request), safe="/")
        if request.headers.get("HX-Request"):
            return Response(status_code=401, headers={"HX-Redirect": f"/login?next={target}"})
        return RedirectResponse(f"/login?next={target}", status_code=303)

    @app.exception_handler(PasswordChangeRequiredError)
    async def password_change(request: Request, _exc: PasswordChangeRequiredError) -> Response:
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "Debe cambiar su contraseña."}, status_code=403)
        return RedirectResponse("/account/password", status_code=303)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> Response:
        if request.url.path.startswith("/api/") or request.headers.get("HX-Request"):
            from ztnms import i18n

            detail = i18n.translate_text(exc.detail) if isinstance(exc.detail, str) else exc.detail
            return JSONResponse(
                {"detail": detail}, status_code=exc.status_code, headers=exc.headers
            )
        info = getattr(request.state, "session_info", None)
        return render(
            request,
            "error.html",
            info,
            status_code=exc.status_code,
            status=exc.status_code,
            detail=exc.detail,
        )

    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

    from ztnms.web.routes import (
        audit,
        auth_pages,
        backups,
        catalog,
        data,
        documents,
        events,
        health,
        interfaces,
        inventory,
        monpolicies,
        policies,
        pop_map,
        pop_rules,
        users,
    )
    from ztnms.web.routes import pops as pops_routes

    app.include_router(health.router)
    app.include_router(auth_pages.router)
    app.include_router(users.router)
    app.include_router(documents.router)
    app.include_router(events.router)
    app.include_router(policies.router)
    app.include_router(monpolicies.router)
    app.include_router(catalog.router)
    app.include_router(pop_rules.router)  # before inventory: /inventory/pops/rules vs /pops/{id}
    app.include_router(pop_map.router)  # same reason: /inventory/pops/map vs /pops/{id}
    app.include_router(interfaces.router)  # before inventory: /inventory/interfaces vs /nodes
    app.include_router(inventory.router)
    app.include_router(pops_routes.pops_router)
    app.include_router(pops_routes.sites_alias_router)  # old name of the same API
    app.include_router(data.router)
    app.include_router(audit.router)
    app.include_router(backups.router)

    for m in modules.modules:
        if m.router is not None:
            app.include_router(
                m.router(), prefix=f"/m/{m.name}", dependencies=[Depends(current_session)]
            )
        if m.api_router is not None:
            app.include_router(
                m.api_router(),
                prefix=f"/api/v1/{m.api_prefix or m.name}",
                dependencies=[Depends(current_session)],
            )
        for prefix, factory in m.extra_api:
            app.include_router(
                factory(), prefix=f"/api/v1/{prefix}", dependencies=[Depends(current_session)]
            )

    return app
