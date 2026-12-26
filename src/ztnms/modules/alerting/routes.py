"""Pages and API of the ``alerting`` module: active alerts and history, alert detail with ack and
labels, the trap log, and the rules (defaults read-only, the operator's editable)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError

from ztnms.core import alert_query, auth, import_jobs
from ztnms.core.alert_rules import RuleSpec
from ztnms.core.models import Alert, AlertLabel, AlertRule, Node, Site
from ztnms.i18n import translate_text as _t
from ztnms.modules.alerting import (
    condition,
    loop_signals,
    service,
    trap_engine,
    trap_routes,
    trap_view,
)
from ztnms.modules.alerting import rules as ar
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Viewer = Annotated[auth.SessionInfo, Depends(require_permission("alerting.view"))]
Acker = Annotated[auth.SessionInfo, Depends(require_permission("alerting.ack"))]
RuleAdmin = Annotated[auth.SessionInfo, Depends(require_permission("alerting.rules"))]

pages = APIRouter()
api = APIRouter()
SEVERITIES = ("critical", "warning", "info")
TRAP_KINDS = ("trap", "trap_rejected", "trap_repeat")
PAGE = 100


def _int(value: Any) -> int | None:
    return int(value) if str(value or "").strip().lstrip("-").isdigit() else None


async def _form(request: Request) -> dict[str, str]:
    return {k: v for k, v in (await request.form()).items() if isinstance(v, str)}


def _can(request: Request, info: auth.SessionInfo, perm: str) -> bool:
    from ztnms.core.roles import UserRole

    return UserRole(info.user.role).at_least(get_state(request).permissions[perm])


async def list_alerts(
    db: DB,
    *,
    view: str = "active",
    severity: str = "",
    node: str = "",
    site: str = "",
    limit: int = PAGE,
    node_id: int | None = None,
) -> list[dict[str, Any]]:
    stmt = (
        select(Alert, Node, Site.name)
        .outerjoin(Node, Node.id == Alert.node_id)
        .outerjoin(Site, Site.id == Node.site_id)
    )
    if view == "history":
        stmt = stmt.where(Alert.state == "resolved").order_by(Alert.resolved_at.desc())
    else:
        stmt = stmt.where(Alert.state.in_(service.OPEN_STATES)).order_by(
            text("CASE alert.severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END"),
            Alert.opened_at.desc(),
        )
    if severity in SEVERITIES:
        stmt = stmt.where(Alert.severity == severity)
    if node_id is not None:
        stmt = stmt.where(Alert.node_id == node_id)
    if site:
        stmt = stmt.where(Site.name == site)
    if node.strip():
        like = f"%{node.strip()}%"
        stmt = stmt.where(
            or_(
                Node.display_name.ilike(like),
                Node.sys_name.ilike(like),
                func.text(Node.mgmt_ip).like(like),
            )
        )
    rows = (await db.execute(stmt.limit(limit))).all()
    return [
        {
            "id": a.id,
            "severity": a.severity,
            "state": a.state,
            "title": a.title,
            "source": a.source,
            "node_id": a.node_id,
            "node": (n.shown_name or str(n.mgmt_ip)) if n is not None else None,
            "node_name": n.shown_name if n is not None else None,
            "node_ip": str(n.mgmt_ip) if n is not None else None,
            "site": site_name,
            "value": a.value,
            "opened_at": a.opened_at,
            "last_seen_at": a.last_seen_at,
            "acked_by": a.acked_by,
            "resolved_at": a.resolved_at,
            "resolved_by": a.resolved_by,
            "root_cause": a.root_cause,
        }
        for a, n, site_name in rows
    ]


async def counts(db: DB) -> dict[str, int]:
    rows = dict(
        (
            await db.execute(
                select(Alert.severity, func.count())
                .where(Alert.state == "active")
                .group_by(Alert.severity)
            )
        ).all()
    )
    acked = (
        await db.execute(
            select(func.count()).select_from(Alert).where(Alert.state == "acknowledged")
        )
    ).scalar_one()
    return {**{s: int(rows.get(s, 0)) for s in SEVERITIES}, "acknowledged": int(acked)}


STATE_VIEWS = {
    "abiertas": "Abiertas (pendientes y reconocidas)",
    "pendientes": "Pendientes",
    "reconocidas": "Reconocidas",
    "historial": "Resueltas (todo el historial)",
    "todas": "Todas",
}
VIEW_WORDS = {
    "abiertas": "abiertas",
    "pendientes": "pendientes",
    "reconocidas": "reconocidas",
    "historial": "resueltas",
    "resueltas": "resueltas en 7 días",
    "recientes": "abiertas y resueltas en 24 h",
    "todas": "todas",
}


def _day(value: str) -> datetime | None:
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        return None


async def _filtered(db: DB, flt: alert_query.AlertFilter, page: int) -> dict[str, Any]:
    """One page of the shared filtered query, shaped as the rows of this screen."""
    families = alert_query.catalogue(await alert_query.trap_types(db))
    data = await alert_query.search(
        db, flt, limit=PAGE, offset=(page - 1) * PAGE, families=families
    )
    kind = next((f.label for f in families if f.key == flt.family), flt.family)
    words = [
        _t("ventana (%(h)s h)") % {"h": flt.hours}
        if flt.view == "ventana"
        else _t(VIEW_WORDS.get(flt.view, flt.view))
    ]
    if kind:
        words.append(_t("tipo %(k)s") % {"k": kind})
    if flt.text:
        words.append(_t("texto «%(t)s»") % {"t": flt.text})
    if flt.site_id:
        site = await db.get(Site, flt.site_id)
        words.append(_t("sitio %(s)s") % {"s": site.name if site else flt.site_id})
    if flt.node_id:
        node = await db.get(Node, flt.node_id)
        words.append(
            _t("equipo %(e)s") % {"e": node.shown_name or node.mgmt_ip if node else flt.node_id}
        )
    if flt.severity:
        words.append(_t("severidad %(s)s") % {"s": flt.severity})
    if flt.node_text:
        words.append(_t("nodo «%(t)s»") % {"t": flt.node_text})
    if flt.opened_from:
        words.append(_t("abiertas desde %(d)s") % {"d": f"{flt.opened_from:%Y-%m-%d}"})
    if flt.opened_before:
        words.append(
            _t("abiertas hasta %(d)s") % {"d": f"{flt.opened_before - timedelta(days=1):%Y-%m-%d}"}
        )
    rows = [
        {
            **r,
            "node": r["node_name"] or r["node_ip"],
            "value": None,
            "opened_at": r["since"],
            "last_seen_at": r["last_seen"],
        }
        for r in data["rows"]
    ]
    return {
        "rows": rows,
        "total": data["total"],
        "description": " · ".join(words),
        "pages": max(1, (int(data["total"]) + PAGE - 1) // PAGE),
        "types": [(f.key, f.label) for f in families],
    }


@pages.get("/")
async def alerts_page(
    request: Request,
    db: DB,
    info: Viewer,
    view: str = "active",
    severity: str = "",
    node: str = "",
    site: str = "",
    ventana: str = "",
    horas: Annotated[int, Query(ge=1, le=720)] = 24,
    tipo: Annotated[str, Query(max_length=140)] = "",
    q: Annotated[str, Query(max_length=40)] = "",
    sitio_id: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
    nodo_id: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
    desde: Annotated[str, Query(max_length=10)] = "",
    hasta: Annotated[str, Query(max_length=10)] = "",
    pagina: Annotated[int, Query(ge=1, le=100000)] = 1,
) -> Response:
    view = view if view in ("active", "history") else "active"
    default = "historial" if view == "history" else "abiertas"
    state_view = ventana if ventana in alert_query.VIEWS else default
    named = None
    if site and sitio_id is None:  # the older link that names the site
        named = (await db.execute(select(Site.id).where(Site.name == site))).scalar_one_or_none()
        named = named or 0
    until = _day(hasta)
    flt = alert_query.AlertFilter(
        view=state_view,
        hours=horas,
        family=tipo or None,
        text=q or None,
        site_id=sitio_id if sitio_id is not None else named,
        node_id=nodo_id,
        severity=severity if severity in SEVERITIES else None,
        node_text=node.strip() or None,
        opened_from=_day(desde),
        opened_before=until + timedelta(days=1) if until else None,
    )
    if named == 0:  # a site name nobody has: nothing matches, never «everything»
        flt = replace(flt, site_id=2147483647)
    filtered = await _filtered(db, flt, pagina)
    chosen = any((ventana, tipo, q, sitio_id, nodo_id, severity, node, site, desde, hasta))
    keep = {k: v for k, v in request.query_params.items() if k != "pagina" and v}
    sites = (await db.execute(select(Site.id, Site.name).order_by(Site.name))).all()
    return render(
        request,
        "alerting/alerts.html",
        info,
        rows=filtered["rows"],
        filtered=filtered,
        chosen=chosen,
        counts=await counts(db),
        view=view,
        state_view=state_view,
        state_views=STATE_VIEWS,
        severity=severity,
        node=node,
        site_id=flt.site_id,
        family=tipo,
        desde=desde,
        hasta=hasta,
        page=pagina,
        page_query=urlencode(keep),
        sites=sites,
        severities=SEVERITIES,
        can_ack=_can(request, info, "alerting.ack"),
    )


@pages.get("/alert/{alert_id}")
async def alert_page(request: Request, db: DB, info: Viewer, alert_id: int) -> Response:
    alert = await db.get(Alert, alert_id)
    if alert is None:
        raise HTTPException(404, "Alerta no encontrada.")
    is_loop = alert.source == "trap" and alert.rule_key == loop_signals.RULE
    node = await db.get(Node, alert.node_id) if alert.node_id else None
    labels = (
        (
            await db.execute(
                select(AlertLabel)
                .where(AlertLabel.alert_id == alert_id)
                .order_by(AlertLabel.created_at)
            )
        )
        .scalars()
        .all()
    )
    events = (
        (
            await db.execute(
                text(
                    "SELECT time, kind, severity, message, author, payload FROM "
                    "(SELECT time, id, kind, severity, message, author, payload FROM alert_event "
                    "WHERE alert_id = :a ORDER BY time DESC, id DESC LIMIT :limit) recent "
                    "ORDER BY time, id"
                ),
                {"a": alert_id, "limit": 200 if is_loop else None},
            )
        )
        .mappings()
        .all()
    )
    why = await trap_engine.explain(db, alert)
    proof = None
    if why is not None:  # what opened it stays listed even when later receptions pile up
        proof = [*dict.fromkeys([*why["events"], *(alert.detail.get("events") or [])])]
    trap_proof = (
        (
            await db.execute(
                text(
                    "SELECT id, time, message, payload FROM alert_event "
                    "WHERE id = ANY(:ids) AND kind = 'trap' ORDER BY time, id"
                ),
                {"ids": proof},
            )
        )
        .mappings()
        .all()
        if proof
        else []
    )
    meanings = await trap_view.interpret(db, [t["payload"] or {} for t in trap_proof])
    equipment = (node.shown_name or str(node.mgmt_ip)) if node else "equipo desconocido"
    evidence = [
        {**dict(t), "said": m.short(equipment), "opened_it": bool(why and t["id"] in why["events"])}
        for t, m in zip(trap_proof, meanings, strict=True)
    ]
    from ztnms.core import diagnosis as diagnosis_store
    from ztnms.modules.alerting import correlation_gather

    return render(
        request,
        "alerting/alert.html",
        info,
        diagnosis=await diagnosis_store.for_alert(db, alert_id),
        correlation=await correlation_gather.latest(
            db, alert_id, audits=_can(request, info, "core.audit.view")
        ),
        why=why,
        closing=await condition.of_closed(db, alert) if alert.state == "resolved" else None,
        trap_proof=evidence,
        alert=alert,
        node=node,
        labels=labels,
        events=events,
        loop_labels=loop_signals.LABELS,
        signal_labels=loop_signals.KIND_LABELS,
        loop_site=await db.get(Site, alert.detail.get("site_id")) if is_loop else None,
        label_kinds=service.LABEL_KINDS,
        can_ack=_can(request, info, "alerting.ack"),
        error=request.query_params.get("error"),
    )


async def _act(
    request: Request, db: DB, info: auth.SessionInfo, alert_id: int, action: str
) -> Response:
    alert = await db.get(Alert, alert_id, with_for_update=True)
    if alert is None:
        raise HTTPException(404, "Alerta no encontrada.")
    form = await _form(request)
    user = info.user.username
    try:
        if action == "ack":
            await service.acknowledge(db, alert, user, form.get("note", ""))
        elif action == "resolve":
            await service.resolve(db, alert, by=user, reason="resuelta a mano")
        else:
            await service.add_label(db, alert, form.get("kind", ""), form.get("value", ""), user)
    except service.AlertError as exc:
        await db.rollback()
        return RedirectResponse(f"/m/alerting/alert/{alert_id}?error={exc}", status_code=303)
    await audit_action(
        request,
        db,
        f"alert.{action}",
        object_type="alert",
        object_id=alert_id,
        summary=f"Alerta #{alert_id}: {action}",
        after={"title": alert.title, "severity": alert.severity},
    )
    await db.commit()
    back = form.get("back") or f"/m/alerting/alert/{alert_id}"
    return RedirectResponse(
        back if back.startswith("/m/alerting/") else f"/m/alerting/alert/{alert_id}",
        status_code=303,
    )


@pages.post("/alert/{alert_id}/ack", dependencies=[CSRF])
async def ack(request: Request, db: DB, info: Acker, alert_id: int) -> Response:
    return await _act(request, db, info, alert_id, "ack")


@pages.post("/alert/{alert_id}/resolve", dependencies=[CSRF])
async def resolve(request: Request, db: DB, info: Acker, alert_id: int) -> Response:
    return await _act(request, db, info, alert_id, "resolve")


@pages.post("/alert/{alert_id}/label", dependencies=[CSRF])
async def label(request: Request, db: DB, info: Acker, alert_id: int) -> Response:
    return await _act(request, db, info, alert_id, "label")


# --- traps --------------------------------------------------------------------------------------


async def trap_rows(
    db: DB,
    *,
    kind: str = "",
    node: str = "",
    hours: int = 24,
    event: int | None = None,
    event_at: datetime | None = None,
    loop_only: bool = False,
    oid: str = "",
) -> list[dict[str, Any]]:
    kinds = (kind,) if kind in TRAP_KINDS else TRAP_KINDS
    since = datetime.now(UTC) - timedelta(hours=hours)
    rows = (
        (
            await db.execute(
                text(
                    "SELECT e.id, e.time, e.kind, e.severity, e.message, e.payload, e.node_id, "
                    "n.sys_name, n.display_name, n.mgmt_ip FROM alert_event e "
                    "LEFT JOIN node n ON n.id = e.node_id "
                    "WHERE e.kind = ANY(CAST(:k AS text[])) "
                    "AND ((CAST(:id AS bigint) IS NULL AND e.time >= :s) OR "
                    "     (e.id = :id AND e.time = CAST(:at AS timestamptz))) "
                    "AND (NOT :loop OR e.payload ? 'loop') "
                    "AND (:oid = '' OR e.payload->>'trap_oid' LIKE :oid_like) "
                    "AND (:q = '' OR n.sys_name ILIKE :like OR n.display_name ILIKE :like "
                    "     OR CAST(n.mgmt_ip AS text) LIKE :like "
                    "     OR e.payload->>'source' LIKE :like) "
                    "ORDER BY e.time DESC, e.id DESC LIMIT 200"
                ),
                {
                    "k": list(kinds),
                    "s": since,
                    "q": node.strip(),
                    "like": f"%{node.strip()}%",
                    "id": event,
                    "at": event_at,
                    "loop": loop_only,
                    "oid": oid.strip().strip("."),
                    "oid_like": oid.strip().strip(".").replace("%", "").replace("_", "") + "%",
                },
            )
        )
        .mappings()
        .all()
    )
    received = [r for r in rows if r["kind"] == "trap"]
    meanings = await trap_view.interpret(db, [r["payload"] or {} for r in received])
    said = {r["id"]: m for r, m in zip(received, meanings, strict=True)}
    return [
        {
            **dict(r),
            "node": r["display_name"]
            or r["sys_name"]
            or (str(r["mgmt_ip"]) if r["mgmt_ip"] else None),
            "meaning": said.get(r["id"]),
            "varbinds": (r["payload"] or {}).get("varbinds") or [],
        }
        for r in rows
    ]


@pages.get("/traps")
async def traps_page(
    request: Request,
    db: DB,
    info: Viewer,
    kind: str = "",
    node: str = "",
    hours: int = 24,
    event: int | None = None,
    at: datetime | None = None,
    oid: Annotated[str, Query(max_length=255)] = "",
) -> Response:
    if event is not None and (at is None or at.tzinfo is None):
        raise HTTPException(422, "El trap requiere fecha y zona horaria.")
    hours = min(max(hours, 1), 24 * 30)
    return render(
        request,
        "alerting/traps.html",
        info,
        rows=await trap_rows(
            db, kind=kind, node=node, hours=hours, event=event, event_at=at, oid=oid
        ),
        oid=oid,
        kind=kind,
        node=node,
        hours=hours,
        kinds=TRAP_KINDS,
        counts=await counts(db),
        event=event,
    )


async def loop_rows(db: DB) -> list[dict[str, Any]]:
    rows = (
        await db.scalars(
            select(Alert)
            .where(Alert.rule_key == loop_signals.RULE, Alert.source == "trap")
            .order_by(Alert.last_seen_at.desc(), Alert.id.desc())
            .limit(100)
        )
    ).all()
    site_ids = {row.detail["site_id"] for row in rows}
    site_rows = await db.execute(select(Site.id, Site.name).where(Site.id.in_(site_ids)))
    sites = dict(list(site_rows))
    return [
        {
            "id": row.id,
            "alert_state": row.state,
            **row.detail,
            "site_name": sites.get(row.detail["site_id"]),
        }
        for row in rows
    ]


@pages.get("/loops")
async def loops_page(request: Request, db: DB, info: Viewer) -> Response:
    return render(
        request,
        "alerting/loops.html",
        info,
        incidents=await loop_rows(db),
        signals=await trap_rows(db, kind="trap", loop_only=True),
        counts=await counts(db),
        states=loop_signals.LABELS,
        kinds=loop_signals.KIND_LABELS,
        silence=loop_signals.SILENCE_S,
        window=loop_signals.WINDOW_S,
        cooldown=loop_signals.COOLDOWN_S,
    )


@api.get("/loops")
async def loops_api(db: DB, _info: Viewer) -> dict[str, Any]:
    rows = await trap_rows(db, kind="trap", loop_only=True)
    return {
        "incidents": await loop_rows(db),
        "signals": [
            {"id": r["id"], "at": r["time"], "node": r["node_id"], **r["payload"]["loop"]}
            for r in rows
        ],
    }


# --- rules ----------------------------------------------------------------------------------------


@pages.get("/rules")
async def rules_page(request: Request, db: DB, info: Viewer) -> Response:
    try:
        defaults = ar.load_defaults()
        problem = None
    except ar.RulesFileError as exc:
        defaults, problem = [], str(exc)
    custom = (
        (
            await db.execute(
                select(AlertRule)
                .where(AlertRule.draft.is_(False))
                .order_by(AlertRule.metric_key, AlertRule.id)
            )
        )
        .scalars()
        .all()
    )
    can_edit = _can(request, info, "alerting.rules")
    return render(
        request,
        "alerting/rules.html",
        info,
        defaults=defaults,
        custom=custom,
        problem=problem,
        can_edit=can_edit,
        counts=await counts(db),
        error=request.query_params.get("error"),
        severities=SEVERITIES,
    )


@pages.post("/rules", dependencies=[CSRF])
async def rule_create(request: Request, db: DB, info: RuleAdmin) -> Response:
    f = await _form(request)
    scope = f.get("scope", "global")
    scope_id = _int(f.get("scope_id")) or 0
    if scope not in ("global", "node", "item") or (scope != "global" and not scope_id):
        return RedirectResponse(
            "/m/alerting/rules?error=Ámbito inválido (nodo e ítem piden un id).", status_code=303
        )
    enabled = f.get("enabled", "1") == "1"
    try:
        spec = RuleSpec(
            id="x" + "".join(c for c in f.get("name", "regla").lower() if c.isalnum())[:30]
            or "xregla",
            metric=f.get("metric", "").strip(),
            op=f.get("op", ""),
            trigger=float(f["trigger"]) if f.get("trigger") else None,
            recover=float(f["recover"]) if f.get("recover") else None,
            for_s=int(f.get("for_s") or 0),
            severity=f.get("severity", ""),
        )
    except (ValidationError, ValueError) as exc:
        msg = (
            str(exc).splitlines()[1]
            if isinstance(exc, ValidationError) and len(str(exc).splitlines()) > 1
            else str(exc)
        )
        return RedirectResponse(f"/m/alerting/rules?error={msg[:200]}", status_code=303)
    rule = AlertRule(
        name=(f.get("name") or spec.id)[:120],
        metric_key=spec.metric,
        scope_kind=scope,
        scope_id=scope_id if scope != "global" else 0,
        op=spec.op,
        trigger=spec.trigger,
        recover=spec.recover,
        for_s=spec.for_s,
        severity=spec.severity,
        enabled=enabled,
        created_by=info.user.id,
    )
    db.add(rule)
    await db.flush()
    await audit_action(
        request,
        db,
        "alert_rule.create",
        object_type="alert_rule",
        object_id=rule.id,
        summary=f"Regla «{rule.name}» ({rule.metric_key}, {scope}) "
        + ("creada" if enabled else "creada como desactivación"),
        after={
            "metric": rule.metric_key,
            "op": rule.op,
            "trigger": rule.trigger,
            "severity": rule.severity,
            "scope": scope,
        },
    )
    await db.commit()
    return RedirectResponse("/m/alerting/rules?saved=1", status_code=303)


@pages.post("/rules/{rule_id}/delete", dependencies=[CSRF])
async def rule_delete(request: Request, db: DB, info: RuleAdmin, rule_id: int) -> Response:
    rule = await db.get(AlertRule, rule_id)
    if rule is None:
        raise HTTPException(404, "Regla no encontrada.")
    name = rule.name
    await db.delete(rule)
    await audit_action(
        request,
        db,
        "alert_rule.delete",
        object_type="alert_rule",
        object_id=rule_id,
        summary=f"Regla «{name}» borrada",
    )
    await db.commit()
    return RedirectResponse("/m/alerting/rules?saved=1", status_code=303)


# --- thresholds of an import batch (layer «lote», between global and node) -----------------------


def batch_metrics() -> list[str]:
    """The metrics a batch threshold can name: the ones the built-in rules already cover (a closed
    list: nothing is invented here)."""
    try:
        return sorted({r.metric for r in ar.load_defaults()})
    except ar.RulesFileError:
        return []


def _back(batch: str, **query: str) -> str:
    from urllib.parse import urlencode

    extra = ("&" + urlencode(query)) if query else ""
    return f"/m/discovery/bulk/{batch}?mode=nodes&discover=1{extra}"


@pages.post("/batch/{batch}/rules", dependencies=[CSRF])
async def batch_rule_create(request: Request, db: DB, info: RuleAdmin, batch: str) -> Response:
    """A threshold for the nodes of ONE import batch. Same rule as any other, one layer narrower
    than global and wider than a node."""
    from ztnms.core import candidates

    f = await _form(request)
    if not await candidates.batch_rows(db, batch):
        raise HTTPException(404, "Carga no encontrada.")
    metric = f.get("metric", "").strip()
    if metric not in batch_metrics():
        return RedirectResponse(
            _back(batch, alert_error="Elija una métrica de la lista."), status_code=303
        )
    try:
        spec = RuleSpec(
            id="xlote",
            metric=metric,
            op=f.get("op", ""),
            trigger=float(f["trigger"]) if f.get("trigger") else None,
            recover=float(f["recover"]) if f.get("recover") else None,
            for_s=int(f.get("for_s") or 0),
            severity=f.get("severity", ""),
        )
    except (ValidationError, ValueError) as exc:
        msg = (
            str(exc).splitlines()[1]
            if isinstance(exc, ValidationError) and len(str(exc).splitlines()) > 1
            else str(exc)
        )
        return RedirectResponse(_back(batch, alert_error=msg[:200]), status_code=303)
    enabled = f.get("enabled", "1") == "1"
    # On the preview the threshold is a DRAFT (the import is not confirmed: it takes effect when it
    # is); once the import was confirmed it takes effect at once.
    draft = await import_jobs.latest_job(db, batch) is None
    name = (f.get("name") or f"{metric} (lote)")[:120]
    values = {
        "name": name, "trigger": spec.trigger, "recover": spec.recover, "for_s": spec.for_s,
        "enabled": enabled, "draft": draft,
    }  # fmt: skip
    # ONE rule per batch, metric, severity and operator: sending it again updates it
    existing = (
        await db.execute(
            select(AlertRule).where(
                AlertRule.scope_kind == "lote", AlertRule.scope_value == batch,
                AlertRule.metric_key == spec.metric, AlertRule.severity == spec.severity,
                AlertRule.op == spec.op,
            )
        )
    ).scalar_one_or_none()  # fmt: skip
    rule = existing
    if rule is not None:
        for k, v in values.items():
            setattr(rule, k, v)
    else:
        rule = AlertRule(
            metric_key=spec.metric, scope_kind="lote", scope_id=0, scope_value=batch, op=spec.op,
            severity=spec.severity, created_by=info.user.id, **values,
        )  # fmt: skip
        db.add(rule)
        try:
            async with db.begin_nested():
                await db.flush()
        except IntegrityError:  # two submissions at once: the other one won, update that rule
            db.expunge(rule)
            rule = (
                await db.execute(
                    select(AlertRule).where(
                        AlertRule.scope_kind == "lote", AlertRule.scope_value == batch,
                        AlertRule.metric_key == spec.metric, AlertRule.severity == spec.severity,
                        AlertRule.op == spec.op,
                    )
                )
            ).scalar_one()  # fmt: skip
            for k, v in values.items():
                setattr(rule, k, v)
            existing = rule
    await db.flush()
    await audit_action(
        request, db, "alert_rule.create", object_type="alert_rule", object_id=rule.id,
        summary=f"Umbral del lote: «{rule.name}» ({rule.metric_key}) "
        + ("actualizado" if existing is not None else "creado")
        + (" (borrador: entra en vigor al confirmar la importación)" if draft else "")
        + ("" if enabled else " como desactivación"),
        after={"metric": rule.metric_key, "op": rule.op, "trigger": rule.trigger,
               "severity": rule.severity, "scope": "lote", "batch": batch, "draft": draft},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(_back(batch, alert_saved="1"), status_code=303)


@pages.post("/batch/{batch}/rules/{rule_id}/delete", dependencies=[CSRF])
async def batch_rule_delete(
    request: Request, db: DB, info: RuleAdmin, batch: str, rule_id: int
) -> Response:
    rule = await db.get(AlertRule, rule_id)
    if rule is None or rule.scope_kind != "lote" or rule.scope_value != batch:
        raise HTTPException(404, "Regla no encontrada.")
    name = rule.name
    await db.delete(rule)
    await audit_action(
        request, db, "alert_rule.delete", object_type="alert_rule", object_id=rule_id,
        summary=f"Umbral del lote «{name}» borrado",
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(_back(batch), status_code=303)


# --- API (read only) ------------------------------------------------------------------------------


@api.get("/alerts")
async def alerts_api(
    db: DB, _info: Viewer, view: str = "active", severity: str = "", node: str = "", site: str = ""
) -> dict[str, Any]:
    return {
        "counts": await counts(db),
        "alerts": await list_alerts(db, view=view, severity=severity, node=node, site=site),
    }


@api.get("/traps")
async def traps_api(
    db: DB, _info: Viewer, kind: str = "", node: str = "", hours: int = 24
) -> dict[str, Any]:
    rows = await trap_rows(db, kind=kind, node=node, hours=min(max(hours, 1), 720))
    hidden = ("sys_name", "display_name", "mgmt_ip", "meaning")
    return {
        "traps": [
            {
                **{k: v for k, v in r.items() if k not in hidden},
                "what": r["meaning"].what if r["meaning"] else None,
                "symbol": (r["meaning"].symbol or None) if r["meaning"] else None,
            }
            for r in rows
        ]
    }


# the operator's trap rules live in their own file; same prefix and permissions
pages.include_router(trap_routes.pages)


def _catalog_only() -> None:  # never called: the extractor harvests the words of the dicts above
    _t("Abiertas (pendientes y reconocidas)")
    _t("Pendientes")
    _t("Reconocidas")
    _t("Resueltas (todo el historial)")
    _t("Todas")
    _t("abiertas")
    _t("pendientes")
    _t("reconocidas")
    _t("resueltas")
    _t("resueltas en 7 días")
    _t("abiertas y resueltas en 24 h")
    _t("todas")
