"""Pages and REST of the ``datasources`` module (M12, ADR-045): the «Fuentes de datos» tab.

Every route that changes data is audited; secrets are never rendered, logged or audited."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from ztnms.core import auth
from ztnms.core.models import DataSource
from ztnms.modules.datasources import registry, service, sync
from ztnms.modules.datasources.service import STATUS_LABELS, SourceFormError
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

pages = APIRouter()
api = APIRouter()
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
    return await _list_page(request, db, info, saved=request.query_params.get("saved"))


def _form_page(
    request: Request, info: auth.SessionInfo, source: DataSource | None, error: str | None = None,
    values: dict[str, Any] | None = None, status_code: int = 200,
) -> Response:  # fmt: skip
    types = registry.types()
    return render(
        request,
        "datasources/form.html",
        info,
        source=source,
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
    before = service.snapshot(source) if source is not None else None
    try:
        data = service.parse_form(form)
        box = service.secret_box(get_state(request).settings.secret_key)
        saved = await service.save(db, box, data, source=source)
    except SourceFormError as exc:
        await db.rollback()
        return _form_page(request, info, source, str(exc), values, status_code=422)
    await audit_action(
        request, db, "datasource.update" if source else "datasource.create",
        object_type="data_source", object_id=saved.id, summary=f"Fuente de datos {saved.name}",
        before=before, after=service.snapshot(saved),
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
    try:
        box = service.secret_box(get_state(request).settings.secret_key)
    except SourceFormError as exc:
        return render(request, "datasources/_result.html", info, source=source, ok=False,
                      message=str(exc), outcome=None, action=action)  # fmt: skip
    if action == "test":
        outcome = await service.test_source(box, source)
        service.record_outcome(source, outcome)
        message = None if outcome.ok else outcome.error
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
async def health(db: DB, _info: Viewer) -> JSONResponse:
    """State of every configured source as of its last test or sync. 200 when none is down (or
    none is configured), 503 when an active source does not answer."""
    rows = []
    for s in await service.list_sources(db):
        rows.append(
            {
                "id": s.id,
                "name": s.name,
                "type": s.type,
                "status": service.status_of(s),
                "version": (s.last_sync_summary or {}).get("version"),
                "checked_age_s": _age_s(s.last_checked_at),
                "last_sync_age_s": _age_s(s.last_sync_at),
                "error": s.last_error,
            }
        )
    down = [r for r in rows if r["status"] == "unreachable"]
    status = "none" if not rows else "degraded" if down else "ok"
    return JSONResponse({"status": status, "sources": rows}, status_code=503 if down else 200)
