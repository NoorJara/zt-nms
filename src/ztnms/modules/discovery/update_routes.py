"""«Actualizar nodos existentes» (ADR-067), the second operation of «Importar nodos».

Upload, column mapping and preview are the import's own screens (``routes.py``); this file holds
what is specific to the update: the preview page of its changes, the confirmation (which can also
queue discovery starting at identification for nodes whose IP or SNMP credential changed)
and the discard."""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from ztnms.core import auth, candidates, events, node_update, pipeline
from ztnms.core.models import Node
from ztnms.core.roles import UserRole
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Editor = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.edit"))]
update_pages = APIRouter()
PAGE = 100
MAX_NODE_EVENTS = 500


def require_edit(request: Request, info: auth.SessionInfo) -> None:
    """Updating existing nodes edits the inventory: it needs that permission, not only «agregar»."""
    if not UserRole(info.user.role).at_least(get_state(request).permissions["core.inventory.edit"]):
        raise HTTPException(
            403, "Actualizar nodos existentes requiere permiso de edición del inventario."
        )


def _own(info: auth.SessionInfo, rows: list[Any]) -> None:
    """A load belongs to who prepared it (an administrator may also act on it)."""
    owner = rows[0].created_by if rows else None
    if (
        owner is not None
        and owner != info.user.id
        and not (UserRole(info.user.role).at_least(UserRole.ADMIN))
    ):
        raise HTTPException(403, "Esta carga la preparó otro usuario.")


def can_set_console_name(request: Request, info: auth.SessionInfo) -> bool:
    """The permission of the node page for the expected name (``cli.manage``)."""
    needed = get_state(request).permissions.get("cli.manage")
    return needed is not None and UserRole(info.user.role).at_least(needed)


_CONSOLE_AUDIT = {
    "console": ("node.console_line", "línea de consola SAFE"),
    "console_credential": ("node.console_line", "credencial SAFE"),
    "console_name": ("node.console_expected_name", "nombre esperado en la consola SAFE"),
}


async def _audit_renames(
    request: Request, db: Any, renames: list[dict[str, Any]], batch: str
) -> None:
    """One ``node.rename`` per node: the name also says what its console line must answer."""
    for r in renames:
        await audit_action(
            request, db, "node.rename", object_type="node", object_id=r["node_id"],
            summary="Nombre cambiado por planilla",
            before={"display_name": r["old"]},
            after={"display_name": r["new"], "batch": batch},
        )  # fmt: skip


async def _audit_consoles(
    request: Request, db: Any, batch: str, items: list[dict[str, Any]]
) -> None:
    """The same records the node page leaves, one per node and thing changed."""
    for item in items:
        action, what = _CONSOLE_AUDIT[item["field"]]
        if item["field"] == "console":
            before, after = (
                {"console_server_id": v[0], "console_port": v[1]}
                for v in (item["old"], item["new"])
            )
        else:
            column = (
                "console_credential_id"
                if item["field"] == "console_credential"
                else "console_expected_name"
            )
            before, after = {column: item["old"]}, {column: item["new"]}
        await audit_action(
            request, db, action, object_type="node", object_id=item["node_id"],
            summary=f"Actualización desde planilla: {what}", before=before,
            after={**after, "batch": batch},
        )  # fmt: skip


def _filter(rows: list[Any], result: str) -> list[Any]:
    if result not in node_update.RESULT_LABELS:
        return rows
    return [
        r
        for r in rows
        if (result == node_update.UPDATE and r.status == candidates.Status.ADDED)
        or (r.status != candidates.Status.ADDED and (r.data or {}).get("result") == result)
    ]


async def preview_page(
    request: Request, db: Any, info: Any, batch: str, rows: list[Any]
) -> Response:
    """The preview of an update (the batch screen of the import renders it)."""
    qp = request.query_params
    result = qp.get("result", "")
    shown = _filter(rows, result)
    page = int(qp["page"]) if qp.get("page", "").isdigit() and int(qp["page"]) > 0 else 1
    pending = [r for r in rows if r.status == candidates.Status.PENDING]
    scope = await node_update.scope_of(db, pending)
    effects = node_update.effects_of(pending)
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
        console_rows=[
            r
            for r in shown[(page - 1) * PAGE : page * PAGE]
            if (r.data or {}).get("console") or (r.data or {}).get("console_asked")
        ],
        console_kinds=node_update.CONSOLE_KINDS,
        fields=node_update.FIELDS,
        pending=len(pending),
        stale=node_update.needs_regeneration(pending),
        done=sum(1 for r in rows if r.status == candidates.Status.ADDED),
        change_count=sum(len((r.data or {}).get("changes") or []) for r in pending),
        scope=scope,
        others=sum(s.others for s in scope),
        effects=effects,
        flash=qp.get("flash", ""),
        error=qp.get("error", ""),
        queued=qp.get("queued", ""),
    )


@update_pages.post("/bulk/{batch}/update/regenerate", dependencies=[CSRF])
async def update_regenerate(request: Request, db: DB, info: Editor, batch: str) -> Response:
    """A preview that does not say what was approved is rewritten for the operator to look at."""
    rows = await node_update.batch_rows(db, batch)
    if not rows:
        raise HTTPException(404, "Carga no encontrada.")
    _own(info, rows)
    count = await node_update.regenerate_destinations(db, batch)
    await audit_action(
        request, db, "candidate.update_regenerate", object_type="candidate_batch",
        object_id=batch, summary=f"Vista previa regenerada: {count} fila(s) de consola",
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"/m/discovery/bulk/{batch}?mode=update", status_code=303)


@update_pages.post("/bulk/{batch}/update/confirm", dependencies=[CSRF])
async def update_confirm(request: Request, db: DB, info: Editor, batch: str) -> Response:
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    rows = await node_update.batch_rows(db, batch)
    _own(info, rows)
    if get_state(request).modules.get("cli") is None and any(
        c["field"] in node_update.CONSOLE_FIELDS
        for r in rows
        if r.status == candidates.Status.PENDING
        for c in (r.data or {}).get("changes") or []
    ):
        message = "La consola SAFE necesita el módulo CLI activo: no se aplicó nada."
        return RedirectResponse(
            f"/m/discovery/bulk/{batch}?mode=update&error={quote(message)}", status_code=303
        )
    try:
        async with db.begin_nested():
            res = await node_update.confirm(
                db, batch, user_id=info.user.id, ack_shared=form.get("ack_shared") == "1",
                can_set_console_name=can_set_console_name(request, info),
            )  # fmt: skip
            queued = 0
            if res["identify"] and form.get("run_identify") == "1":
                stages = get_state(request).modules.pipeline_stages
                if stages:
                    for node_id in res["identify"]:
                        if await pipeline.enqueue(db, node_id, stages, only=["identify"]):
                            queued += 1
            if not res["again"]:
                await _history(db, res)
    except candidates.CandidateError as exc:
        return RedirectResponse(
            f"/m/discovery/bulk/{batch}?mode=update&error={quote(str(exc))}", status_code=303
        )
    if res["again"]:
        msg = "Esta carga ya se había aplicado: no se repitió ningún cambio."
        return RedirectResponse(
            f"/m/discovery/bulk/{batch}?mode=update&flash={quote(msg)}", status_code=303
        )
    await audit_action(
        request, db, "candidate.update_confirm", object_type="candidate_batch", object_id=batch,
        summary=(
            f"Actualización de nodos existentes: {res['changes']} cambios "
            f"en {len(res['nodes'])} nodos"
            + (f", {res['conflicts']} en conflicto" if res["conflicts"] else "")
            + (f", {res['failed']} con error" if res["failed"] else "")
        ),
        after={**{k: res[k] for k in ("applied", "failed", "conflicts", "changes")},
               "nodes": len(res["nodes"]), "identify_nodes": len(res["identify"]),
               "access_nodes": len(res["access"]), "identify_queued": queued,
               "sample": res["sample"]},
    )  # fmt: skip
    await _audit_renames(request, db, res["renames"], batch)
    await _audit_consoles(request, db, batch, res["console"])
    await db.commit()
    msg = f"Se aplicaron {res['changes']} cambios en {len(res['nodes'])} nodos."
    if res["conflicts"]:
        msg += f" {res['conflicts']} filas en conflicto (un valor cambió desde la vista previa)."
    if res["failed"]:
        msg += f" {res['failed']} filas no se pudieron aplicar."
    q = f"?mode=update&flash={quote(msg)}&access={len(res['access'])}&idn={len(res['identify'])}"
    if queued:
        q += f"&queued={queued}"
    return RedirectResponse(f"/m/discovery/bulk/{batch}{q}", status_code=303)


async def _history(db: Any, res: dict[str, Any]) -> None:
    """One event per node that changed, so the node's own history says what happened to it."""
    for item in res["history"][:MAX_NODE_EVENTS]:
        node = await db.get(Node, item["node_id"])
        if node is None:
            continue
        await events.emit(
            db, "node_updated", f"Nodo {node.mgmt_ip}: datos actualizados desde una lista",
            node_id=node.id,
            data={"node": await events.node_ref(db, node), "changes": item["changes"]},
        )  # fmt: skip


@update_pages.post("/bulk/{batch}/update/discard", dependencies=[CSRF])
async def update_discard(request: Request, db: DB, info: Editor, batch: str) -> Response:
    rows = await node_update.batch_rows(db, batch)
    if not rows:
        raise HTTPException(404, "Carga no encontrada.")
    _own(info, rows)
    n = 0
    for r in rows:
        if r.status != candidates.Status.ADDED:
            await db.delete(r)
            n += 1
    await audit_action(
        request, db, "candidate.update_discard", object_type="candidate_batch", object_id=batch,
        summary=f"Actualización de nodos existentes descartada ({n} filas); no se cambió nada",
    )  # fmt: skip
    await db.commit()
    return RedirectResponse("/m/discovery/bulk?mode=update&discarded=1", status_code=303)
