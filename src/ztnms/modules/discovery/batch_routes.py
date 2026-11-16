"""The batch screens of an import: «Elegir qué monitorear» (by capability, over the catalog the
discovery saved) and «Verificar el resultado» (waiting for a first sample / measuring / error).

Nothing here queries a device: it chooses and activates over the saved catalog
(``core.batch_review``) and reads what the poller already recorded."""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select, text

from ztnms.core import auth, batch_review, candidates, monpolicy
from ztnms.core.models import CatalogItem, MonitoredItem, MonitoringPolicy, Node, Site
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Adder = Annotated[auth.SessionInfo, Depends(require_permission("discovery.add_node"))]
batch_pages = APIRouter()
PAGE = 50
WAIT, MEASURING, ERROR = "waiting", "measuring", "error"
LABELS = {
    WAIT: "esperando primera muestra",
    MEASURING: "midiendo",
    ERROR: "error de lectura",
}


async def _form(request: Request) -> dict[str, str]:
    return {k: v for k, v in (await request.form()).items() if isinstance(v, str)}


async def _batch_label(db: Any, batch: str) -> str:
    from ztnms.modules.discovery.routes import _batch_label as label

    rows = await candidates.batch_rows(db, batch)
    return label(rows) if rows else batch[:8]


def _nodes_or_404(all_nodes: list[batch_review.BatchNode]) -> None:
    if not all_nodes:
        raise HTTPException(404, "Este lote no tiene nodos creados todavía.")


def _cli_installed(request: Request) -> bool:
    return "cli" in get_state(request).modules.names


@batch_pages.get("/bulk/{batch}/review")
async def review_page(request: Request, db: DB, info: Adder, batch: str) -> Response:
    qp = request.query_params
    flt = batch_review.Filters.of(qp)
    everything = await batch_review.nodes(db, batch)
    _nodes_or_404(everything)
    shown = await batch_review.nodes(db, batch, flt)
    policy_id = qp.get("policy", "")
    ticked = {k: v for k, v in qp.items() if k.startswith(("cap_", "other_", "metric_")) and v}
    if policy_id.isdigit() and not ticked:
        ticked = batch_review.selection_from_policy(await monpolicy.rules_of(db, int(policy_id)))
    sel = batch_review.selection_from_form(ticked)
    plan = await batch_review.plan(db, sel, [n.id for n in shown]) if sel else None
    held = int(
        (
            await db.execute(
                select(func.count())
                .select_from(Node)
                .where(
                    Node.attrs["import_batch"].astext == batch,
                    Node.attrs["import_review"].astext == "true",
                )
            )
        ).scalar_one()
    )
    policies = list(
        (await db.execute(select(MonitoringPolicy).order_by(MonitoringPolicy.name))).scalars()
    )
    groups, others = await batch_review.groups(db, shown)
    by_section = {
        key: [g for g in groups if batch_review.SECTION_OF.get(g.category) == key]
        for key, _label, _cats in batch_review.SECTIONS
    }
    return render(
        request,
        "discovery/bulk_review.html",
        info,
        batch=batch,
        label=await _batch_label(db, batch),
        flt=flt,
        facets=batch_review.facets(everything),
        counts=batch_review.counts(everything),
        total=len(everything),
        shown=len(shown),
        sections=batch_review.SECTIONS,
        by_section=by_section,
        others=others,
        ticked=ticked,
        plan=plan,
        policies=policies,
        policy_id=policy_id,
        held=held,
        ssh_pending=sum(1 for n in shown if n.ssh in ("pending", "unregistered")),
        ssh_changed=sum(1 for n in shown if n.ssh == "changed"),
        lldp_waiting=sum(1 for n in shown if n.lldp_waits_identity),
        states=batch_review.STATE_LABELS,
        activated=qp.get("activated"),
        closed=qp.get("closed"),
        retried=qp.get("retried"),
        stale=qp.get("stale"),
    )  # fmt: skip


@batch_pages.post("/bulk/{batch}/review/apply", dependencies=[CSRF])
async def review_apply(request: Request, db: DB, info: Adder, batch: str) -> Response:
    form = await _form(request)
    flt = batch_review.Filters.of(form)
    shown = await batch_review.nodes(db, batch, flt)
    sel = batch_review.selection_from_form(form)
    back = {**flt.query(), **dict.fromkeys(sel.fields(), "1")}
    if not sel:
        return RedirectResponse(
            f"/m/discovery/bulk/{batch}/review?{urlencode(flt.query())}", status_code=303
        )
    # Confirming is a second step: what the operator saw (items and nodes) must still be what
    # would happen, or the screen is shown again with the new numbers.
    plan = await batch_review.plan(db, sel, [n.id for n in shown])
    seen = (form.get("expect_items", ""), form.get("expect_nodes", ""))
    if seen != (str(plan.items), str(plan.nodes)):
        return RedirectResponse(
            f"/m/discovery/bulk/{batch}/review?{urlencode({**back, 'stale': '1'})}", status_code=303
        )
    # nothing to activate yet (the import job has not created the nodes): said, and audited as 0
    done = await batch_review.apply(db, sel, [n.id for n in shown], user_id=info.user.id)
    await audit_action(
        request, db, "batch.activate", object_type="candidate_batch", object_id=batch,
        summary=f"Lote: {done.to_activate} ítems activados en {plan.nodes} nodos "
                f"(sobre el catálogo guardado, sin consultar los equipos)",
        after={"items": done.to_activate, "already": done.already, "nodes": plan.nodes,
               "intervals_s": {str(k): v for k, v in plan.intervals.items()},
               "capabilities": sorted(sel.fields()), "filters": flt.query()},
    )  # fmt: skip
    await db.commit()
    if not shown:
        return RedirectResponse(f"/m/discovery/bulk/{batch}/progress", status_code=303)
    q = urlencode({**flt.query(), "activated": str(done.to_activate)})
    return RedirectResponse(f"/m/discovery/bulk/{batch}/results?{q}", status_code=303)


@batch_pages.post("/bulk/{batch}/review/close", dependencies=[CSRF])
async def review_close(request: Request, db: DB, info: Adder, batch: str) -> Response:
    n = await batch_review.close_review(db, batch)
    await audit_action(
        request, db, "batch.review_close", object_type="candidate_batch", object_id=batch,
        summary=f"Revisión del lote cerrada: {n} nodos vuelven a seguir las políticas",
        after={"nodes": n},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"/m/discovery/bulk/{batch}/review?closed={n}", status_code=303)


@batch_pages.post("/bulk/{batch}/review/retry", dependencies=[CSRF])
async def review_retry(request: Request, db: DB, info: Adder, batch: str) -> Response:
    """Queue the discovery again for nodes whose discovery failed, was partial or did not finish
    (all of them under the filters, or one node). The batch stays in review: nothing is
    activated."""
    from ztnms.core import pipeline

    form = await _form(request)
    flt = batch_review.Filters.of(form)
    shown = await batch_review.nodes(db, batch, flt)
    if form.get("node_id", "").isdigit():
        shown = [n for n in shown if n.id == int(form["node_id"])]
    stages = get_state(request).modules.pipeline_stages
    queued = 0
    for n in shown:
        if n.state == "complete":
            continue
        # a node that could not even be identified goes through the whole pipeline again
        only = None if n.state == "failed" else ["discover"]
        if await pipeline.enqueue(db, n.id, stages, only=only):
            queued += 1
    await audit_action(
        request, db, "batch.retry_discovery", object_type="candidate_batch", object_id=batch,
        summary=f"Lote: se reintenta el discovery de {queued} nodos (sin activar nada)",
        after={"nodes": queued, "filters": flt.query(), "node_id": form.get("node_id") or None},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(
        f"/m/discovery/bulk/{batch}/review?{urlencode({**flt.query(), 'retried': str(queued)})}",
        status_code=303,
    )


def _locate(groups: list[Any], others: list[Any], category: str, key: str, metric: str) -> Any:
    if metric:
        return next((o for o in others if o.category == category and o.metric == metric), None)
    return next((g for g in groups if g.category == category and g.key == key), None)


@batch_pages.get("/bulk/{batch}/gap")
async def gap_page(request: Request, db: DB, info: Adder, batch: str) -> Response:
    """The nodes of the batch where a capability is not found (observed absent after a complete
    discovery, or still to verify) with the known reason for each and what can be done about it."""
    qp = request.query_params
    flt = batch_review.Filters.of(qp)
    category, cap, kind = qp.get("category", ""), qp.get("cap", ""), qp.get("kind", "absent")
    shown = await batch_review.nodes(db, batch, flt)
    _nodes_or_404(shown)
    groups, others = await batch_review.groups(db, shown)
    stat = _locate(groups, others, category, cap, "")
    if stat is None:
        raise HTTPException(404, "Capacidad desconocida.")
    ids = stat.pending if kind == "pending" else stat.absent
    by_id = {n.id: n for n in shown}
    page = max(1, int(qp["page"])) if qp.get("page", "").isdigit() else 1
    cli = _cli_installed(request)
    rows = []
    for i in ids[(page - 1) * PAGE : page * PAGE]:
        reason, actions = batch_review.gap_reason(by_id[i], category, cli_installed=cli)
        rows.append({"node": by_id[i], "reason": reason, "actions": actions})
    retryable = sum(1 for i in ids if by_id[i].state != "complete")
    return render(
        request, "discovery/bulk_gap.html", info, batch=batch, stat=stat, kind=kind, rows=rows,
        total=len(ids), page=page, pages=max(1, (len(ids) + PAGE - 1) // PAGE), flt=flt,
        states=batch_review.STATE_LABELS, retryable=retryable, category=category, cap=cap,
        section=batch_review.SECTION_LABEL.get(batch_review.SECTION_OF.get(category, ""), "Otras"),
    )  # fmt: skip


@batch_pages.get("/bulk/{batch}/found")
async def found_page(request: Request, db: DB, info: Adder, batch: str) -> Response:
    """The rows behind «Encontrada»: per node, how many items of the capability its catalog has
    and how many are already active."""
    qp = request.query_params
    flt = batch_review.Filters.of(qp)
    category, cap, metric = qp.get("category", ""), qp.get("cap", ""), qp.get("metric", "")
    shown = await batch_review.nodes(db, batch, flt)
    _nodes_or_404(shown)
    groups, others = await batch_review.groups(db, shown)
    stat = _locate(groups, others, category, cap, metric)
    if stat is None:
        raise HTTPException(404, "Capacidad desconocida.")
    if metric:
        metrics = [metric]
        label = f"{metric} ({category})"
    else:
        from ztnms.core import expected

        metrics = list(next(c for c in expected.of(category) if c.key == cap).metrics)
        label = stat.label
    per_node = await batch_review.found_rows(db, [n.id for n in shown], category, metrics)
    by_id = {n.id: n for n in shown}
    ordered = [i for i in by_id if i in per_node]
    page = max(1, int(qp["page"])) if qp.get("page", "").isdigit() else 1
    rows = [
        {"node": by_id[i], "items": per_node[i][0], "active": per_node[i][1]}
        for i in ordered[(page - 1) * PAGE : page * PAGE]
    ]
    return render(
        request, "discovery/bulk_found.html", info, batch=batch, label=label, rows=rows,
        total=len(ordered), page=page, pages=max(1, (len(ordered) + PAGE - 1) // PAGE), flt=flt,
        category=category, cap=cap, metric=metric,
    )  # fmt: skip


# --- verify the result -------------------------------------------------------------------

_STATE_SQL = """
CASE WHEN m.last_error IS NOT NULL THEN 'error'
     WHEN m.last_at IS NOT NULL AND m.last_at >= m.created_at THEN 'measuring'
     ELSE 'waiting' END
"""


@batch_pages.get("/bulk/{batch}/results")
async def results_page(request: Request, db: DB, info: Adder, batch: str) -> Response:
    """How many ACTIVE items of the batch's nodes have a valid sample taken after they were
    activated (measuring), are still waiting for it, or failed to read; each counter opens its
    list."""
    qp = request.query_params
    flt = batch_review.Filters.of(qp)
    shown = await batch_review.nodes(db, batch, flt)
    _nodes_or_404(shown)
    ids = [n.id for n in shown]
    base = (
        "FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id "
        "WHERE m.enabled AND c.gone_at IS NULL AND c.node_id = ANY(:ids)"
    )
    rows = (
        await db.execute(
            text(f"SELECT {_STATE_SQL} AS st, count(*) AS n {base} GROUP BY st"),
            {"ids": ids},
        )
    ).all()
    counts = {WAIT: 0, MEASURING: 0, ERROR: 0, **{r.st: int(r.n) for r in rows}}
    state = qp.get("show", "")  # which counter was opened (``state`` is the discovery filter)
    listing: list[dict[str, Any]] = []
    total = 0
    page = max(1, int(qp["page"])) if qp.get("page", "").isdigit() else 1
    if state in LABELS:
        total = counts[state]
        found = (
            await db.execute(
                text(
                    "SELECT c.node_id, c.id AS item_id, c.category, c.metric_key, c.instance, "
                    "m.last_error, m.last_at, m.created_at "
                    f"{base} AND ({_STATE_SQL}) = :st "
                    "ORDER BY c.node_id, c.id LIMIT :lim OFFSET :off"
                ),
                {"ids": ids, "st": state, "lim": PAGE, "off": (page - 1) * PAGE},
            )
        ).mappings().all()  # fmt: skip
        by_id = {n.id: n for n in shown}
        listing = [{**dict(r), "node": by_id[r["node_id"]]} for r in found]
    waiting_nodes = sum(1 for n in shown if n.state in ("pending",))
    return render(
        request, "discovery/bulk_results.html", info, batch=batch,
        label=await _batch_label(db, batch), counts=counts, state=state, labels=LABELS,
        listing=listing, total=total, page=page, pages=max(1, (total + PAGE - 1) // PAGE),
        flt=flt, facets=batch_review.facets(await batch_review.nodes(db, batch)),
        nodes_total=len(shown), waiting_nodes=waiting_nodes, activated=qp.get("activated"),
        states=batch_review.STATE_LABELS, node_states=batch_review.counts(shown),
    )  # fmt: skip


_ = (CatalogItem, MonitoredItem, Site)  # (models of the queries above, kept explicit)
