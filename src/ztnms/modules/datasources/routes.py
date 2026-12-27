"""Pages and REST of the ``datasources`` module (M12, ADR-045): the «Fuentes de datos» tab.

Every route that changes data is audited; secrets are never rendered, logged or audited."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import select

from ztnms.core import auth
from ztnms.core.crypto import CryptoError
from ztnms.core.logging import get_logger
from ztnms.core.models import DataSource, Node, Site
from ztnms.core.roles import UserRole
from ztnms.modules.datasources import cache, queries, registry, service, sync, transport
from ztnms.modules.datasources.service import STATUS_LABELS, SourceFormError
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

log = get_logger("ztnms.datasources")
pages = APIRouter()
api = APIRouter()
pops_api = APIRouter()
nodes_api = APIRouter()
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("datasources.view"))]
Manager = Annotated[auth.SessionInfo, Depends(require_permission("datasources.manage"))]


def _age_s(moment: datetime | None) -> int | None:
    return None if moment is None else max(0, int((datetime.now(UTC) - moment).total_seconds()))


async def _get(db: DB, source_id: int) -> DataSource:
    source = await db.get(DataSource, source_id)
    if source is None:
        raise HTTPException(404, "Fuente no encontrada.")
    return source


async def _list_page(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: Any
) -> Response:
    sources = await service.list_sources(db)
    return render(
        request,
        "datasources/index.html",
        info,
        sources=sources,
        status_of=service.status_of,
        status_labels=STATUS_LABELS,
        types=registry.types(),
        age=_age_s,
        status_code=status_code,
        **ctx,
    )


@pages.get("/")
async def index(request: Request, db: DB, info: Manager) -> Response:
    return await _list_page(
        request, db, info, saved=request.query_params.get("saved"),
        gone=request.query_params.get("gone"),
    )  # fmt: skip


def _form_page(
    request: Request, info: auth.SessionInfo, source: DataSource | None, error: str | None = None,
    values: dict[str, Any] | None = None, status_code: int = 200,
) -> Response:  # fmt: skip
    types = registry.types()
    bound = False
    if source is not None and source.secret_enc:
        try:
            registry.get(source.type).validate_uri(source.uri)  # an address no longer accepted
            bound = service.secret_is_bound(
                service.secret_box(get_state(request).settings.secret_key), source
            )
        except (SourceFormError, CryptoError, ValueError, KeyError):
            bound = False
    return render(
        request,
        "datasources/form.html",
        info,
        source=source,
        secret_bound=bound,
        types=types,
        schema_example=registry.get("neo4j").default_schema(),
        schema_text=registry.schema_json(source) if source and source.schema_map else "",
        error=error,
        values=values or {},
        status_code=status_code,
    )


@pages.get("/new")
async def new_form(request: Request, info: Manager) -> Response:
    return _form_page(request, info, None)


@pages.get("/{source_id}/edit")
async def edit_form(request: Request, db: DB, info: Manager, source_id: int) -> Response:
    return _form_page(request, info, await _get(db, source_id))


async def _save(
    request: Request, db: DB, info: auth.SessionInfo, source: DataSource | None
) -> Response:
    form = await request.form()
    values = {k: v for k, v in form.items() if k not in ("secret", "csrf_token")}
    before: dict[str, Any] = {}  # filled by save() from the row as it is when locked
    try:
        data = service.parse_form(form)
        box = service.secret_box(get_state(request).settings.secret_key)
        saved = await service.save(db, box, data, source=source, before=before)
    except service.SourceGoneError:
        await db.rollback()
        return RedirectResponse("/m/datasources/?gone=1", status_code=303)
    except SourceFormError as exc:
        await db.rollback()
        if source is not None:
            await db.refresh(source)  # the rollback expired it; the form reads its fields
        return _form_page(request, info, source, str(exc), values, status_code=422)
    await audit_action(
        request, db, "datasource.update" if source else "datasource.create",
        object_type="data_source", object_id=saved.id, summary=f"Fuente de datos {saved.name}",
        before=before or None, after=service.snapshot(saved),
    )  # fmt: skip
    await db.commit()
    return RedirectResponse("/m/datasources/?saved=1", status_code=303)


@pages.post("/", dependencies=[CSRF])
async def create(request: Request, db: DB, info: Manager) -> Response:
    return await _save(request, db, info, None)


@pages.post("/{source_id}", dependencies=[CSRF])
async def update(request: Request, db: DB, info: Manager, source_id: int) -> Response:
    return await _save(request, db, info, await _get(db, source_id))


@pages.post("/{source_id}/delete", dependencies=[CSRF])
async def delete(request: Request, db: DB, info: Manager, source_id: int) -> Response:
    source = await _get(db, source_id)
    await audit_action(
        request, db, "datasource.delete", object_type="data_source", object_id=source.id,
        summary=f"Fuente de datos {source.name} borrada", before=service.snapshot(source),
    )  # fmt: skip
    await db.delete(source)
    await db.commit()
    return RedirectResponse("/m/datasources/", status_code=303)


async def _act(
    request: Request, db: DB, info: auth.SessionInfo, source_id: int, *, action: str
) -> Response:
    source = await _get(db, source_id)
    if not source.active:  # the screen disables the buttons; the server must refuse as well
        return render(request, "datasources/_result.html", info, source=source, ok=False,
                      message="La fuente está desactivada: actívela para probarla o sincronizarla.",
                      outcome=None, action=action)  # fmt: skip
    try:
        box = service.secret_box(get_state(request).settings.secret_key)
    except SourceFormError as exc:
        return render(request, "datasources/_result.html", info, source=source, ok=False,
                      message=str(exc), outcome=None, action=action)  # fmt: skip
    if action == "test":
        used_generation = source.generation
        outcome = await service.test_source(box, source)
        if await cache.unchanged(db, source.id, used_generation):
            service.record_outcome(source, outcome)
            message = None if outcome.ok else outcome.error
        else:  # the address was edited while testing: that answer is not the new address's
            await db.refresh(source)
            outcome = registry.TestOutcome(False, error=cache.CHANGED)
            message = cache.CHANGED
    else:
        summary = await sync.sync_source(db, box, source)
        outcome = registry.TestOutcome(
            bool(summary["ok"]), summary.get("version"), summary.get("counts"), summary.get("error")
        )
        message = None if outcome.ok else outcome.error
    await audit_action(
        request, db, f"datasource.{action}", object_type="data_source", object_id=source.id,
        summary=f"{'Prueba' if action == 'test' else 'Sincronización'} de {source.name}: "
        f"{'ok' if outcome.ok else 'sin respuesta'}",
    )  # fmt: skip
    await db.commit()
    return render(request, "datasources/_result.html", info, source=source, ok=outcome.ok,
                  message=message, outcome=outcome, action=action)  # fmt: skip


@pages.post("/{source_id}/test", dependencies=[CSRF])
async def test_connection(request: Request, db: DB, info: Manager, source_id: int) -> Response:
    return await _act(request, db, info, source_id, action="test")


@pages.post("/{source_id}/sync", dependencies=[CSRF])
async def sync_now(request: Request, db: DB, info: Manager, source_id: int) -> Response:
    return await _act(request, db, info, source_id, action="sync")


# --- REST ----------------------------------------------------------------------------------------


@api.get("/health")
async def health(request: Request, db: DB, info: Viewer) -> JSONResponse:
    """State of every configured source as of its last test or sync. 200 when none is down (or
    none is configured), 503 when an active source does not answer."""
    needed = get_state(request).permissions["datasources.manage"]
    manages = UserRole(info.user.role).at_least(needed)
    rows = []
    for s in await service.list_sources(db):
        error = s.last_error if manages or not s.last_error else "detalle solo para administradores"
        rows.append(
            {
                "id": s.id,
                "name": s.name,
                "type": s.type,
                "status": service.status_of(s),
                "version": (s.last_sync_summary or {}).get("version"),
                "checked_age_s": _age_s(s.last_checked_at),
                "last_sync_age_s": _age_s(s.last_sync_at),
                "error": error,
            }
        )
    down = [r for r in rows if r["status"] == "unreachable"]
    status = "none" if not rows else "degraded" if down else "ok"
    return JSONResponse({"status": status, "sources": rows}, status_code=503 if down else 200)


# --- the transport sections (POP page, node page) and their REST ---------------------------------

NOTICE_NO_KEY = "No se puede descifrar la credencial de la fuente (falta ZTNMS_SECRET_KEY)."


async def _pop_views(
    request: Request, db: DB, nemo: str, *, to: str | None, hops: int, logical: bool
) -> tuple[list[dict[str, Any]], str | None]:
    """The views and, if something prevents them, a notice. Never raises: the rest of zt-nms must
    work the same with the source down, not configured or misconfigured."""
    try:
        box = service.secret_box(get_state(request).settings.secret_key)
        return await transport.pop_views(
            db, box, nemo, path_to=to, max_hops=hops, include_logical=logical
        ), None
    except SourceFormError:
        return [], NOTICE_NO_KEY
    except Exception as exc:  # a bug or a corrupt row must not break the page
        log.warning("transport_pop_failed", error=type(exc).__name__)
        await db.rollback()
        return [], "La capa de transporte no está disponible en este momento."


async def _node_views(
    request: Request, db: DB, node: Node
) -> tuple[list[dict[str, Any]], str | None]:
    try:
        box = service.secret_box(get_state(request).settings.secret_key)
        return await transport.node_views(db, box, node), None
    except SourceFormError:
        return [], NOTICE_NO_KEY
    except Exception as exc:
        log.warning("transport_node_failed", error=type(exc).__name__)
        await db.rollback()
        return [], "La capa de transporte no está disponible en este momento."


def _view_ctx(request: Request) -> dict[str, Any]:
    role = getattr(request.state, "viewer", None)
    return {
        "tech_label": queries.tech_label,
        "can_manage": bool(
            role and role.role.at_least(get_state(request).permissions["datasources.manage"])
        ),
    }


async def _host_states(db: DB, views: list[dict[str, Any]]) -> dict[str, transport.HostState]:
    """How zt-nms monitors the hosts of the graph; never breaks the page (no states: none shown)."""
    try:
        return await transport.host_states(db, transport.graph_hosts(views))
    except Exception as exc:
        log.warning("transport_host_states_failed", error=type(exc).__name__)
        await db.rollback()
        return {}


@pages.get("/fragments/pop/{nemo}")
async def pop_fragment(
    request: Request, db: DB, info: Viewer, nemo: str,
    to: str = "", hops: int = 12, logical: str = "",
) -> Response:  # fmt: skip
    """HTMX fragment of the POP page: «Transporte (grafo externo)». ``to`` picks a destination."""
    dest = to.strip().upper() or None
    views, notice = await _pop_views(
        request, db, nemo, to=dest, hops=queries.clamp_hops(hops), logical=bool(logical)
    )
    states = await _host_states(db, views)
    return render(
        request, "datasources/_pop.html", info, nemo=nemo, views=views, notice=notice,
        host_state=states,
        to=dest or "", hops=queries.clamp_hops(hops), logical=bool(logical), **_view_ctx(request),
    )  # fmt: skip


@pages.get("/fragments/node/{node_id}")
async def node_fragment(request: Request, db: DB, info: Viewer, node_id: int) -> Response:
    """HTMX fragment of the node page: «En el grafo externo»."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    views, notice = await _node_views(request, db, node)
    return render(
        request, "datasources/_node.html", info, node=node, views=views, notice=notice,
        **_view_ctx(request),
    )  # fmt: skip


@pops_api.get("/{nemonico}/transport")
async def pop_transport(
    request: Request, db: DB, _info: Viewer, nemonico: str,
    to: str | None = None, max_hops: int = 12, include_logical: bool = False,
) -> JSONResponse:  # fmt: skip
    """The transport of a POP from the external graph: equipment, links (technology, type, physical
    or logical) and, with ``to``, the shortest path to another POP (physical links unless
    ``include_logical``). Each source says if its data is live, cached or stale (and how old)."""
    site = (await db.execute(select(Site).where(Site.nemonico == nemonico))).scalar_one_or_none()
    if site is None:
        raise HTTPException(404, "POP no encontrado.")
    views, notice = await _pop_views(
        request, db, nemonico, to=(to or "").strip().upper() or None,
        hops=queries.clamp_hops(max_hops), logical=include_logical,
    )  # fmt: skip
    body = transport.pop_json(nemonico, views, await _host_states(db, views))
    body["notice"] = notice or (None if views else "No hay fuentes de datos activas.")
    return JSONResponse(body)


@nodes_api.get("/{node_id}/graph")
async def node_graph(request: Request, db: DB, _info: Viewer, node_id: int) -> JSONResponse:
    """The Host of a node in the external graph (matched by management IP, else by name), with its
    neighbours, radios and services."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    views, notice = await _node_views(request, db, node)
    body = transport.node_json(node_id, views)
    body["notice"] = notice or (None if views else "No hay fuentes de datos activas.")
    return JSONResponse(body)
