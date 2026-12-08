"""The batch screens of an import: «Elegir qué monitorear» (by capability, over the catalog the
discovery saved) and «Verificar el resultado» (waiting for a first sample / measuring / error).

Choosing and activating work over the saved catalog (``core.batch_review``) and read what the
poller already recorded. The one thing that asks devices is «probar un OID en los seleccionados»
(ADR-065): it only queues a probe; the worker asks, in bounded waves, and the results are saved."""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select, text

from ztnms.core import auth, batch_review, candidates, custom_items, monpolicy
from ztnms.core.models import CatalogItem, MonitoredItem, MonitoringPolicy, Node, Site
from ztnms.modules.discovery import oid_probe, ownership
from ztnms.web.app import render
from ztnms.web.audit import actor, audit_action
from ztnms.web.deps import CSRF_LARGE, DB, LARGE_FORM_FIELDS, get_state, require_permission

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
    return {
        k: v
        for k, v in (await request.form(max_fields=LARGE_FORM_FIELDS)).items()
        if isinstance(v, str)
    }


async def _batch_label(db: Any, batch: str) -> str:
    from ztnms.modules.discovery.routes import _batch_label as label

    rows = await candidates.batch_rows(db, batch)
    return label(rows) if rows else batch[:8]


def _nodes_or_404(all_nodes: list[batch_review.BatchNode]) -> None:
    if not all_nodes:
        raise HTTPException(404, "Este lote no tiene nodos creados todavía.")


def _cli_installed(request: Request) -> bool:
    return "cli" in get_state(request).modules.names


def _skipped(data: Any) -> set[int]:
    """Nodes the operator left out of this activation (``skip_<id>``)."""
    return {int(k[5:]) for k in data if k.startswith("skip_") and k[5:].isdigit()}


@batch_pages.get("/bulk/{batch}/review")
async def review_page(request: Request, db: DB, info: Adder, batch: str) -> Response:
    await ownership.own_batch(db, info, batch)
    qp = request.query_params
    flt = batch_review.Filters.of(qp)
    everything = await batch_review.nodes(db, batch)
    _nodes_or_404(everything)
    shown = await batch_review.nodes(db, batch, flt)
    policy_id = qp.get("policy", "")
    ticked = {
        k: v for k, v in qp.items() if k.startswith(("cap_", "other_", "metric_", "if_")) and v
    }
    if policy_id.isdigit() and not ticked:
        ticked = batch_review.selection_from_policy(await monpolicy.rules_of(db, int(policy_id)))
    sel = batch_review.selection_from_form(ticked)
    skipped = _skipped(qp)
    chosen = [n.id for n in shown if n.id not in skipped]
    plan = await batch_review.plan(db, sel, chosen) if sel else None
    iface_rows, iface_total = (
        await batch_review.interface_rows(db, plan) if plan is not None else ([], 0)
    )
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
        shown_nodes=shown,
        skipped=skipped,
        chosen=len(chosen),
        sections=batch_review.SECTIONS,
        by_section=by_section,
        others=others,
        ticked=ticked,
        plan=plan,
        iface_rows=iface_rows,
        iface_total=iface_total,
        if_saved=qp.get("if_saved", ""),
        if_error=qp.get("if_error", ""),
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


@batch_pages.post("/bulk/{batch}/review/apply", dependencies=[CSRF_LARGE])
async def review_apply(request: Request, db: DB, info: Adder, batch: str) -> Response:
    await ownership.own_batch(db, info, batch)
    form = await _form(request)
    flt = batch_review.Filters.of(form)
    shown = await batch_review.nodes(db, batch, flt)
    sel = batch_review.selection_from_form(form)
    skipped = _skipped(form)
    back = {**flt.query(), **sel.query(), **{f"skip_{i}": "1" for i in sorted(skipped)}}
    if not sel:
        return RedirectResponse(
            f"/m/discovery/bulk/{batch}/review?{urlencode(flt.query())}", status_code=303
        )
    # Confirming is a second step: what the operator saw (items and nodes) must still be what
    # would happen, or the screen is shown again with the new numbers.
    chosen = [n.id for n in shown if n.id not in skipped]
    plan = await batch_review.plan(db, sel, chosen)
    seen = (form.get("expect_items", ""), form.get("expect_nodes", ""))
    if seen != (str(plan.items), str(plan.nodes)):
        return RedirectResponse(
            f"/m/discovery/bulk/{batch}/review?{urlencode({**back, 'stale': '1'})}", status_code=303
        )
    # nothing to activate yet (the import job has not created the nodes): said, and audited as 0
    done = await batch_review.apply(db, sel, chosen, user_id=info.user.id)
    await audit_action(
        request, db, "batch.activate", object_type="candidate_batch", object_id=batch,
        summary=f"Lote: {done.to_activate} ítems activados en {plan.nodes} nodos "
                f"(sobre el catálogo guardado, sin consultar los equipos)",
        after={"items": done.to_activate, "already": done.already, "nodes": plan.nodes,
               "intervals_s": {str(k): v for k, v in plan.intervals.items()},
               "capabilities": sorted(sel.fields()), "interfaces": sel.iface,
               "filters": flt.query(), "excluded_nodes": sorted(skipped)},
    )  # fmt: skip
    await db.commit()
    if not shown:
        return RedirectResponse(f"/m/discovery/bulk/{batch}/progress", status_code=303)
    q = urlencode({**flt.query(), "activated": str(done.to_activate)})
    return RedirectResponse(f"/m/discovery/bulk/{batch}/results?{q}", status_code=303)


@batch_pages.post("/bulk/{batch}/review/save-policy", dependencies=[CSRF_LARGE])
async def review_save_policy(request: Request, db: DB, info: Adder, batch: str) -> Response:
    await ownership.own_batch(db, info, batch)
    """Keep the selection (capabilities and interface criteria) as a reusable monitoring policy
    for future discoveries; optionally bind it to this batch's nodes so their re-discoveries
    follow it."""
    from ztnms.core.roles import UserRole

    state = get_state(request)
    if not UserRole(info.user.role).at_least(state.permissions["core.monpolicy.manage"]):
        raise HTTPException(403, "Guardar políticas requiere permiso de gestión de políticas.")
    form = await _form(request)
    flt = batch_review.Filters.of(form)
    sel = batch_review.selection_from_form(form)
    back = {**flt.query(), **sel.query()}
    if not sel.rules:
        return RedirectResponse(
            f"/m/discovery/bulk/{batch}/review?"
            + urlencode({**back, "if_error": "Marque capacidades antes de guardar la política."}),
            status_code=303,
        )
    rules = [
        {
            "category": r.category,
            "match": r.match.model_dump(exclude_defaults=True),
            "interval_s": None,
        }
        for r in sel.rules
    ]
    try:
        policy = await monpolicy.create_policy(
            db, form.get("policy_name", ""), f"Guardada desde el lote {batch[:8]}", rules,
            user_id=info.user.id,
        )  # fmt: skip
        bound = bool(form.get("bind"))
        if bound:
            await monpolicy.add_binding(db, policy.id, "lote", batch, by=actor(request))
            await candidates.mark_named(db, batch)
            await monpolicy.record_authorization(
                db, actor(request), via="revisión del lote", policy=policy,
                scope_type="lote", scope_value=batch,
                node_ids=await monpolicy.nodes_for_scope(db, "lote", batch),
            )  # fmt: skip
    except monpolicy.MonPolicyError as exc:
        await db.rollback()
        return RedirectResponse(
            f"/m/discovery/bulk/{batch}/review?" + urlencode({**back, "if_error": str(exc)}),
            status_code=303,
        )
    await audit_action(
        request, db, "batch.policy_saved", object_type="monitoring_policy", object_id=policy.id,
        summary=f"Política «{policy.name}» guardada desde el lote"
        + (" y asociada a sus nodos" if bound else ""),
        after={"name": policy.name, "interfaces": sel.iface, "bound_to_batch": bound},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(
        f"/m/discovery/bulk/{batch}/review?" + urlencode({**back, "if_saved": policy.name}),
        status_code=303,
    )


@batch_pages.post("/bulk/{batch}/review/close", dependencies=[CSRF_LARGE])
async def review_close(request: Request, db: DB, info: Adder, batch: str) -> Response:
    await ownership.own_batch(db, info, batch)
    n = await batch_review.close_review(db, batch)
    await audit_action(
        request, db, "batch.review_close", object_type="candidate_batch", object_id=batch,
        summary=f"Revisión del lote cerrada: {n} nodos vuelven a seguir las políticas",
        after={"nodes": n},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"/m/discovery/bulk/{batch}/review?closed={n}", status_code=303)


@batch_pages.post("/bulk/{batch}/review/retry", dependencies=[CSRF_LARGE])
async def review_retry(request: Request, db: DB, info: Adder, batch: str) -> Response:
    await ownership.own_batch(db, info, batch)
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
    await ownership.own_batch(db, info, batch)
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
        all_ids=ids[:oid_probe.MAX_NODES], oid_error=qp.get("oid_error", ""),
        value_types=custom_items.VALUE_TYPE_LABELS,
        section=batch_review.SECTION_LABEL.get(batch_review.SECTION_OF.get(category, ""), "Otras"),
    )  # fmt: skip


@batch_pages.get("/bulk/{batch}/found")
async def found_page(request: Request, db: DB, info: Adder, batch: str) -> Response:
    await ownership.own_batch(db, info, batch)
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
    await ownership.own_batch(db, info, batch)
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


# --- «Probar un OID en los seleccionados» from «Ver brechas» (ADR-065) ---------------------


def _safe_back(batch: str, value: str) -> str:
    """Where to return on a mistake: only a screen of this batch."""
    prefix = f"/m/discovery/bulk/{batch}/"
    return value if value.startswith(prefix) and "\n" not in value else f"{prefix}review"


def _with(url: str, **params: str) -> str:
    return url + ("&" if "?" in url else "?") + urlencode(params)


async def _probe_or_404(db: Any, batch: str, probe_id: int) -> Any:
    from ztnms.core.models import OidProbe

    probe = await db.get(OidProbe, probe_id)
    if probe is None or probe.batch != batch:
        raise HTTPException(404, "Prueba de OID no encontrada.")
    return probe


@batch_pages.post("/bulk/{batch}/oid/probe", dependencies=[CSRF_LARGE])
async def oid_probe_start(request: Request, db: DB, info: Adder, batch: str) -> Response:
    await ownership.own_batch(db, info, batch)
    form = await request.form()
    back = _safe_back(batch, str(form.get("back") or ""))
    key = "all_ids" if form.get("scope") == "all" else "node_ids"
    ids = [int(str(v)) for v in form.getlist(key) if str(v).isdigit()]
    try:
        spec = custom_items.validate(
            str(form.get("name", "")),
            str(form.get("oid", "")),
            str(form.get("value_type", "gauge")),
            str(form.get("unit", "")),
            str(form.get("interval_s", "300") or "300"),
        )  # fmt: skip
        probe = await oid_probe.create(
            db, batch=batch, user_id=info.user.id, spec=spec,
            name_oid=str(form.get("name_oid", "")), node_ids=ids,
        )  # fmt: skip
    except (custom_items.CustomItemError, oid_probe.ProbeError) as exc:
        await db.rollback()
        return RedirectResponse(_with(back, oid_error=str(exc)[:200]), status_code=303)
    await audit_action(
        request, db, "oid_probe.run", object_type="candidate_batch", object_id=batch,
        summary=f"Prueba del OID {spec.oid} en {len(ids)} nodos",
        after={"oid": spec.oid, "name": spec.name, "nodes": len(ids)},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"/m/discovery/bulk/{batch}/oid/{probe.id}", status_code=303)


async def _results(db: Any, probe_id: int) -> list[tuple[Any, Any, str]]:
    from ztnms.core.models import OidProbeResult

    rows = (
        await db.execute(
            select(OidProbeResult, Node, Site.nemonico)
            .join(Node, Node.id == OidProbeResult.node_id)
            .outerjoin(Site, Site.id == Node.site_id)
            .where(OidProbeResult.probe_id == probe_id)
            .order_by(Node.mgmt_ip)
        )
    ).all()
    return [(r, n, s or "") for r, n, s in rows]


@batch_pages.get("/bulk/{batch}/oid/{probe_id}")
async def oid_probe_page(
    request: Request, db: DB, info: Adder, batch: str, probe_id: int
) -> Response:
    await ownership.own_batch(db, info, batch)
    probe = await _probe_or_404(db, batch, probe_id)
    rows = await _results(db, probe_id)
    counts: dict[str, int] = {}
    for r, _n, _s in rows:
        counts[r.status] = counts.get(r.status, 0) + 1
    template = (
        "discovery/_bulk_oid_body.html"
        if request.headers.get("HX-Request") == "true"
        else "discovery/bulk_oid.html"
    )
    return render(
        request, template, info, batch=batch, probe=probe, rows=rows, counts=counts,
        labels=oid_probe.STATUS_LABELS, running=probe.status in ("queued", "running"),
        stale=request.query_params.get("stale", ""), error=request.query_params.get("error", ""),
        type_label=custom_items.VALUE_TYPE_LABELS.get(probe.value_type, probe.value_type),
    )  # fmt: skip


def _picks(form: Any) -> oid_probe.Selection:
    return oid_probe.parse_selection([str(v) for v in form.getlist("pick")])


@batch_pages.post("/bulk/{batch}/oid/{probe_id}/review", dependencies=[CSRF_LARGE])
async def oid_probe_review(
    request: Request, db: DB, info: Adder, batch: str, probe_id: int
) -> Response:
    await ownership.own_batch(db, info, batch)
    """Before activating: nodes, instances, metric name, type, unit, interval and how many items are
    new, already active or an existing operator exception. Nothing is created here."""
    probe = await _probe_or_404(db, batch, probe_id)
    selection = _picks(await request.form())
    base = f"/m/discovery/bulk/{batch}/oid/{probe_id}"
    try:
        plan = await oid_probe.plan(db, probe, selection)
    except oid_probe.StaleSelectionError as exc:
        return RedirectResponse(_with(base, stale=str(exc)), status_code=303)
    except oid_probe.ProbeError as exc:
        return RedirectResponse(_with(base, error=str(exc)), status_code=303)
    return render(
        request, "discovery/bulk_oid_review.html", info, batch=batch, probe=probe, plan=plan,
        picks=[f"{n}|{o}" for n, oids in selection.items() for o in oids],
        type_label=custom_items.VALUE_TYPE_LABELS.get(probe.value_type, probe.value_type),
    )  # fmt: skip


@batch_pages.post("/bulk/{batch}/oid/{probe_id}/apply", dependencies=[CSRF_LARGE])
async def oid_probe_apply(
    request: Request, db: DB, info: Adder, batch: str, probe_id: int
) -> Response:
    await ownership.own_batch(db, info, batch)
    probe = await _probe_or_404(db, batch, probe_id)
    form = await request.form()
    selection = _picks(form)
    base = f"/m/discovery/bulk/{batch}/oid/{probe_id}"
    factory = get_state(request).session_factory
    try:
        done = await oid_probe.apply(
            factory, probe.id, selection, str(form.get("expect", "")), user_id=info.user.id
        )
    except oid_probe.StaleSelectionError as exc:
        return RedirectResponse(_with(base, stale=str(exc)), status_code=303)
    except oid_probe.ProbeError as exc:
        return RedirectResponse(_with(base, error=str(exc)), status_code=303)
    await audit_action(
        request, db, "oid_probe.apply", object_type="candidate_batch", object_id=batch,
        summary=f"OID {probe.oid}: {done['created']} ítems activados, "
        f"{done['already']} ya activos, {done['excepted']} excepciones respetadas",
        after={"oid": probe.oid, "name": probe.name, **done},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"{base}/verify?activated={done['created']}", status_code=303)


@batch_pages.get("/bulk/{batch}/oid/{probe_id}/verify")
async def oid_probe_verify(
    request: Request, db: DB, info: Adder, batch: str, probe_id: int
) -> Response:
    await ownership.own_batch(db, info, batch)
    """Waiting for the first sample / measuring / read error for the items of the confirmed
    selection, with their detail, and the ones that were already active."""
    probe = await _probe_or_404(db, batch, probe_id)
    rows = await oid_probe.verify_rows(db, probe)
    counts = {WAIT: 0, MEASURING: 0, ERROR: 0}
    for r in rows:
        counts[r["state"]] += 1
    template = (
        "discovery/_bulk_oid_verify_body.html"
        if request.headers.get("HX-Request") == "true"
        else "discovery/bulk_oid_verify.html"
    )
    activated = request.query_params.get("activated", "")
    return render(
        request, template, info, batch=batch, probe=probe, rows=rows, counts=counts, labels=LABELS,
        activated=activated, waiting=counts[WAIT] > 0,
        already=sum(1 for r in rows if r["was_active"]),
    )  # fmt: skip
