"""«Actualizar coordenadas de nodos existentes» (ADR-067), an option of «Importar nodos».

Upload, column mapping and preview are the import's own screens (``routes.py``); this file holds
what is specific to the coordinates update: the preview page of its rows, the confirmation
(inventory only: no discovery, no monitoring change) and the discard."""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from ztnms.core import auth, candidates, node_update
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, require_permission

Adder = Annotated[auth.SessionInfo, Depends(require_permission("discovery.add_node"))]
update_pages = APIRouter()
PAGE = 100


def _filter(rows: list[Any], result: str) -> list[Any]:
    if result not in node_update.RESULT_LABELS:
        return rows
    return [
        r
        for r in rows
        if (result == node_update.UPDATE and r.status == candidates.Status.ADDED)
        or (r.status != candidates.Status.ADDED and (r.data or {}).get("result") == result)
    ]


def preview_page(request: Request, info: Any, batch: str, rows: list[Any]) -> Response:
    """The preview of a coordinates update (the batch screen of the import renders it)."""
    qp = request.query_params
    result = qp.get("result", "")
    shown = _filter(rows, result)
    page = int(qp["page"]) if qp.get("page", "").isdigit() and int(qp["page"]) > 0 else 1
    pending = [r for r in rows if r.status == candidates.Status.PENDING]
    scope = node_update.scope_of(pending)
    return render(
        request,
        "discovery/update_batch.html",
        info,
        batch=batch,
        rows=shown[(page - 1) * PAGE : page * PAGE],
        total=len(shown),
        page=page,
        pages=max((len(shown) + PAGE - 1) // PAGE, 1),
        result=result,
        counts=node_update.counts_of(rows),
        labels=node_update.RESULT_LABELS,
        pending=len(pending),
        done=sum(1 for r in rows if r.status == candidates.Status.ADDED),
        scope=scope,
        others=sum(s.others for s in scope),
        flash=qp.get("flash", ""),
        error=qp.get("error", ""),
    )


@update_pages.post("/bulk/{batch}/coords/confirm", dependencies=[CSRF])
async def coords_confirm(request: Request, db: DB, info: Adder, batch: str) -> Response:
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    try:
        async with db.begin_nested():
            res = await node_update.confirm(
                db, batch, user_id=info.user.id, ack_shared=form.get("ack_shared") == "1"
            )
    except candidates.CandidateError as exc:
        return RedirectResponse(
            f"/m/discovery/bulk/{batch}?error={quote(str(exc))}", status_code=303
        )
    await audit_action(
        request, db, "candidate.coords_confirm", object_type="candidate_batch", object_id=batch,
        summary=(
            f"Coordenadas de nodos existentes: {res['applied']} filas, {res['sites']} sitios "
            "con coordenadas nuevas (solo inventario)"
        ),
        after=res,
    )  # fmt: skip
    await db.commit()
    msg = f"Se actualizaron las coordenadas de {res['sites']} sitios ({res['applied']} filas)."
    if res["failed"]:
        msg += f" {res['failed']} filas no se pudieron aplicar."
    return RedirectResponse(f"/m/discovery/bulk/{batch}?flash={quote(msg)}", status_code=303)


@update_pages.post("/bulk/{batch}/coords/discard", dependencies=[CSRF])
async def coords_discard(request: Request, db: DB, info: Adder, batch: str) -> Response:
    rows = await node_update.batch_rows(db, batch)
    if not rows:
        raise HTTPException(404, "Carga no encontrada.")
    n = 0
    for r in rows:
        if r.status != candidates.Status.ADDED:
            await db.delete(r)
            n += 1
    await audit_action(
        request, db, "candidate.coords_discard", object_type="candidate_batch", object_id=batch,
        summary=f"Actualización de coordenadas descartada ({n} filas); no se cambió nada",
    )  # fmt: skip
    await db.commit()
    return RedirectResponse("/m/discovery/bulk?discarded=1", status_code=303)
