"""Web of the operator's trap rules: inspect a trap, write a rule, preview it, activate it."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select, text

from ztnms.core import auth
from ztnms.core.models import Site, TrapRule
from ztnms.core.roles import UserRole
from ztnms.modules.alerting import trap_engine, trap_view
from ztnms.modules.alerting import trap_rules as logic
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Viewer = Annotated[auth.SessionInfo, Depends(require_permission("alerting.view"))]
RuleAdmin = Annotated[auth.SessionInfo, Depends(require_permission("alerting.rules"))]
pages = APIRouter()
ROWS, REC_ROWS = 14, 3
SEVERITIES = ("critical", "warning", "info")
PLUMBING = ("1.3.6.1.2.1.1.3.0", "1.3.6.1.6.3.1.1.4.1.0")  # sysUpTime and snmpTrapOID


def _can_edit(request: Request, info: auth.SessionInfo) -> bool:
    needed = get_state(request).permissions.get("alerting.rules")
    return needed is not None and UserRole(info.user.role).at_least(needed)


async def _counts(db: DB) -> dict[str, int]:
    from ztnms.modules.alerting.routes import counts

    return await counts(db)


async def one_trap(db: DB, event_id: int, at: datetime) -> dict[str, Any]:
    row = (
        (
            await db.execute(
                text(
                    "SELECT e.id, e.time, e.kind, e.message, e.payload, e.node_id, e.alert_id, "
                    "n.mgmt_ip, coalesce(n.display_name, n.sys_name) AS node_name, n.site_id, "
                    "s.name AS site FROM alert_event e LEFT JOIN node n ON n.id = e.node_id "
                    "LEFT JOIN site s ON s.id = n.site_id "
                    "WHERE e.id = :id AND e.time = CAST(:at AS timestamptz) AND e.kind = 'trap'"
                ),
                {"id": event_id, "at": at},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "El trap original ya no está disponible.")
    payload = row["payload"] or {}
    varbinds = [{**v, "data_kind": logic.kind_of(v)} for v in payload.get("varbinds") or []]
    meaning = (await trap_view.interpret(db, [payload]))[0]
    used = (
        (
            await db.execute(
                text(
                    "SELECT h.rule_id, r.name, h.kind, h.alert_id FROM trap_rule_hit h "
                    "JOIN trap_rule r ON r.id = h.rule_id WHERE h.event_id = :id ORDER BY h.rule_id"
                ),
                {"id": event_id},
            )
        )
        .mappings()
        .all()
    )
    return {
        **dict(row), "payload": payload, "varbinds": varbinds, "used": used, "meaning": meaning,
    }  # fmt: skip


@pages.get("/traps/event")
async def trap_page(request: Request, db: DB, info: Viewer, id: int, at: datetime) -> Response:
    if at.tzinfo is None:
        raise HTTPException(422, "El trap requiere fecha y zona horaria.")
    trap = await one_trap(db, id, at)
    return render(
        request, "alerting/trap_event.html", info, trap=trap,
        rules=await _rules_for(db, str(trap["payload"].get("trap_oid") or "")),
        counts=await _counts(db), can_edit=_can_edit(request, info), kinds=logic.KINDS,
    )  # fmt: skip


async def _rules_for(db: DB, oid: str) -> list[dict[str, Any]]:
    """The saved rules that watch this notification, to open one instead of writing another."""
    if not oid:
        return []
    out = []
    for row in (await db.scalars(select(TrapRule).order_by(TrapRule.name, TrapRule.id))).all():
        recovery = str((row.definition or {}).get("recovery_oid") or "")
        if oid not in (row.trap_oid, recovery):
            continue
        try:
            words = logic.describe(trap_engine.as_rule(row))[0]
        except ValidationError:
            words = "Definición no legible por esta versión."
        out.append({"rule": row, "words": words, "recovery": oid != row.trap_oid})
    return out


@pages.get("/trap-rules")
async def rules_list(request: Request, db: DB, info: Viewer) -> Response:
    rows = (await db.scalars(select(TrapRule).order_by(TrapRule.name, TrapRule.id))).all()
    found = await db.execute(
        text(
            "SELECT rule_key, count(*) FROM alert WHERE state <> 'resolved' "
            "AND rule_key LIKE 'traprule:%' GROUP BY rule_key"
        )
    )
    open_by: dict[str, int] = {str(key): int(n) for key, n in found}
    items = []
    for row in rows:
        try:
            words = logic.describe(trap_engine.as_rule(row))
        except ValidationError:
            words = ["Definición no legible por esta versión."]
        items.append({"rule": row, "words": words, "open": open_by.get(f"traprule:{row.id}", 0)})
    return render(
        request, "alerting/trap_rules.html", info, items=items, counts=await _counts(db),
        can_edit=_can_edit(request, info), severities=logic.SEVERITY_WORDS,
    )  # fmt: skip


def _blank_form() -> dict[str, str]:
    return {
        "name": "", "family": "", "severity": "warning", "trap_oid": "", "scope_kind": "global",
        "scope_site": "", "scope_node": "", "mode": "once", "count": "3", "window_min": "5",
        "thr_oid": "", "thr_op": "gt", "thr_value": "", "recovery_oid": "",
    }  # fmt: skip


def _form_from_trap(trap: dict[str, Any]) -> dict[str, str]:
    f = _blank_form()
    meaning = trap["meaning"]
    f["trap_oid"] = str(trap["payload"].get("trap_oid") or "")
    f["name"] = (meaning.name or f["trap_oid"])[:120]
    names = {m.oid: m.name for m in meaning.variables}
    i = 0
    for v in trap["varbinds"]:
        if v["oid"] in PLUMBING or i >= ROWS:
            continue
        f[f"row_{i}_oid"] = v["oid"]
        f[f"row_{i}_kind"] = v["data_kind"]
        f[f"row_{i}_value"] = str(v.get("hex") or v.get("value", ""))
        if v["data_kind"] == "mac":
            f[f"row_{i}_value"] = logic.normalize_mac(f[f"row_{i}_value"]) or ""
        f[f"row_{i}_label"] = names.get(str(v["oid"]), str(v["oid"]))[:40]
        f[f"row_{i}_seen"] = str(v.get("value", ""))[:80]
        i += 1
    return f


def _form_from_rule(row: TrapRule) -> dict[str, str]:
    d = logic.Definition.model_validate(row.definition)
    f = _blank_form()
    f.update(
        name=row.name, family=row.family, severity=row.severity, trap_oid=row.trap_oid,
        scope_kind=d.scope_kind, mode=d.mode, count=str(max(d.count, 2)),
        window_min=f"{d.window_s / 60:g}", recovery_oid=d.recovery_oid,
    )  # fmt: skip
    if d.scope_kind != "global":
        f[f"scope_{d.scope_kind}"] = str(d.scope_id)
    if d.threshold:
        f.update(thr_oid=d.threshold.oid, thr_op=d.threshold.op,
                 thr_value=f"{d.threshold.value:g}")  # fmt: skip
    merged: dict[str, dict[str, str]] = {}
    for c in d.conditions:
        merged[f"{c.oid}#{c.op}"] = {"oid": c.oid, "kind": c.kind, "op": c.op, "value": c.value}
    for k in d.group_by:
        hit = next((m for m in merged.values() if m["oid"] == k.oid and "group" not in m), None)
        if hit is None:
            hit = merged[f"{k.oid}#group"] = {"oid": k.oid, "kind": k.kind}
        hit.update(group="1", label=k.label)
    for i, row_values in enumerate(merged.values()):
        for key, value in row_values.items():
            f[f"row_{i}_{key}"] = value
    for i, c in enumerate(d.recovery_conditions):
        f.update({f"rec_{i}_oid": c.oid, f"rec_{i}_kind": c.kind, f"rec_{i}_op": c.op,
                  f"rec_{i}_value": c.value})  # fmt: skip
    return f


def _parse(f: dict[str, str]) -> tuple[dict[str, str], logic.Definition | None, list[str]]:
    """The rule's columns and definition from the form, or the problems in words."""
    errors: list[str] = []
    name = f.get("name", "").strip()
    if not name:
        errors.append("Ponga un nombre a la falla.")
    severity = f.get("severity", "")
    if severity not in SEVERITIES:
        errors.append("Elija la severidad.")
    trap_oid = f.get("trap_oid", "").strip().lstrip(".")
    if not logic.OID.fullmatch(trap_oid):
        errors.append("Indique el OID de la notificación (numérico, 1.3.6.1…).")

    def number(key: str, label: str, default: float) -> float:
        raw = f.get(key, "").strip().replace(",", ".")
        if not raw:
            return default
        try:
            return float(raw)
        except ValueError:
            errors.append(f"{label}: «{raw}» no es un número.")
            return default

    conditions, keys, recovery = [], [], []
    for i in range(ROWS):
        oid = f.get(f"row_{i}_oid", "").strip()
        if not oid:
            continue
        kind = f.get(f"row_{i}_kind") or "text"
        if f.get(f"row_{i}_op"):
            conditions.append(
                {"oid": oid, "kind": kind, "op": f[f"row_{i}_op"],
                 "value": f.get(f"row_{i}_value", "")}
            )  # fmt: skip
        if f.get(f"row_{i}_group"):
            keys.append({"oid": oid, "kind": kind, "label": f.get(f"row_{i}_label", "")[:40]})
    for i in range(REC_ROWS):
        oid = f.get(f"rec_{i}_oid", "").strip()
        if oid and f.get(f"rec_{i}_op"):
            recovery.append(
                {"oid": oid, "kind": f.get(f"rec_{i}_kind") or "text", "op": f[f"rec_{i}_op"],
                 "value": f.get(f"rec_{i}_value", "")}
            )  # fmt: skip
    mode = f.get("mode", "once")
    scope = f.get("scope_kind", "global")
    scope_id = f.get(f"scope_{scope}", "") if scope != "global" else "0"
    threshold = None
    if mode == "value":
        if not f.get("thr_oid", "").strip() or not f.get("thr_value", "").strip():
            errors.append("Para un umbral numérico indique el campo (OID) y el valor.")
        else:
            threshold = {"oid": f["thr_oid"], "op": f.get("thr_op", "gt"),
                         "value": number("thr_value", "Umbral", 0)}  # fmt: skip
    data = {
        "scope_kind": scope,
        "scope_id": int(scope_id) if scope_id.isdigit() else 0,
        "conditions": conditions,
        "group_by": keys,
        "mode": mode,
        "count": int(number("count", "Ocurrencias", 1)) if mode == "count" else 1,
        "window_s": int(number("window_min", "Ventana", 5) * 60),
        "threshold": threshold,
        "recovery_oid": f.get("recovery_oid", ""),
        "recovery_conditions": recovery,
    }
    definition = None
    try:
        definition = logic.Definition.model_validate(data)
    except ValidationError as exc:
        for e in exc.errors()[:8]:
            where = ".".join(str(x) for x in e["loc"])
            message = e["msg"].removeprefix("Value error, ")
            errors.append(f"{where}: {message}" if where else message)
    if (
        definition is not None
        and not errors
        and (problem := logic.overlap_problem(trap_oid, definition))
    ):
        errors.append(problem)
    columns = {"name": name[:120], "family": f.get("family", "").strip()[:60],
               "severity": severity, "trap_oid": trap_oid}  # fmt: skip
    return columns, definition if not errors else None, errors


async def _editor(
    request: Request, db: DB, info: auth.SessionInfo, f: dict[str, str], *,
    rule: TrapRule | None, errors: list[str] | None = None, preview: Any = None,
    words: list[str] | None = None, status: int = 200,
) -> Response:  # fmt: skip
    sites = (await db.execute(select(Site.id, Site.name).order_by(Site.name))).all()
    nodes = [
        (n.id, f"{n.display_name or n.sys_name or 'nombre pendiente'} · {n.mgmt_ip}")
        for n in await trap_engine.node_names(db)
    ]
    used = max([int(k.split("_")[1]) for k in f if k.startswith("row_") and f[k]] or [-1])
    # what the MIBs call the notification and each field, next to the numeric OID
    oids = {v for k, v in f.items() if k.endswith("_oid") and k.startswith("row_") and v}
    said = (
        await trap_view.interpret(
            db, [{"trap_oid": f.get("trap_oid"), "varbinds": [{"oid": o} for o in sorted(oids)]}]
        )
    )[0]
    return render(
        request, "alerting/trap_rule_edit.html", info, f=f, rule=rule, errors=errors or [],
        preview=preview, words=words, sites=sites, nodes=nodes, kinds=logic.KINDS,
        meaning=said, symbols={v.oid: v.symbol for v in said.variables if v.symbol},
        operators=logic.OPERATORS, op_words=logic.OP_WORDS, severities=logic.SEVERITY_WORDS,
        rows=min(ROWS, max(used + 3, 6)), rec_rows=REC_ROWS, counts=await _counts(db),
        can_edit=_can_edit(request, info), saved=request.query_params.get("saved"),
        status_code=status,
    )  # fmt: skip


@pages.get("/trap-rules/new")
async def rule_new(
    request: Request, db: DB, info: RuleAdmin, event: int | None = None, at: datetime | None = None
) -> Response:
    f = _blank_form()
    if event is not None:
        if at is None or at.tzinfo is None:
            raise HTTPException(422, "El trap requiere fecha y zona horaria.")
        f = _form_from_trap(await one_trap(db, event, at))
    return await _editor(request, db, info, f, rule=None)


@pages.get("/trap-rules/{rule_id}")
async def rule_page(request: Request, db: DB, info: Viewer, rule_id: int) -> Response:
    rule = await db.get(TrapRule, rule_id)
    if rule is None:
        raise HTTPException(404, "Regla no encontrada.")
    return await _editor(
        request, db, info, _form_from_rule(rule), rule=rule,
        words=logic.describe(trap_engine.as_rule(rule)),
    )  # fmt: skip


async def _form(request: Request) -> dict[str, str]:
    return {k: str(v)[:300] for k, v in (await request.form()).items()}


@pages.post("/trap-rules/preview", dependencies=[CSRF])
async def rule_preview(request: Request, db: DB, info: RuleAdmin) -> Response:
    """What this rule would have done with the saved traps. Writes nothing and notifies nobody."""
    f = await _form(request)
    rule = await db.get(TrapRule, int(f["rule_id"])) if f.get("rule_id", "").isdigit() else None
    columns, definition, errors = _parse(f)
    if definition is None:
        return await _editor(request, db, info, f, rule=rule, errors=errors, status=422)
    draft = logic.Rule(0, columns["name"], columns["family"], columns["severity"],
                       columns["trap_oid"], definition)  # fmt: skip
    raw = f.get("preview_days", "7")
    days = min(max(int(raw), 1), 30) if raw.isdigit() else 7
    oids = [draft.trap_oid, *([definition.recovery_oid] if definition.recovery_oid else [])]
    events, summarised = await trap_engine.saved_traps(db, oids, since_hours=days * 24)
    result = logic.simulate(draft, events)
    preview = {
        "days": days,
        "result": result,
        "summarised": summarised,
        "groups": sorted(result.groups.values(), key=lambda g: (-g.matches, g.key))[:20],
        "examples": result.examples,
        "incomplete": result.incomplete[:8],
        "missing_fields": sorted({m for _, fields in result.incomplete for m in fields}),
    }
    return await _editor(
        request, db, info, f, rule=rule, preview=preview, words=logic.describe(draft)
    )


@pages.post("/trap-rules", dependencies=[CSRF])
async def rule_create(request: Request, db: DB, info: RuleAdmin) -> Response:
    return await _save(request, db, info, None)


@pages.post("/trap-rules/{rule_id}", dependencies=[CSRF])
async def rule_update(request: Request, db: DB, info: RuleAdmin, rule_id: int) -> Response:
    rule = await db.get(TrapRule, rule_id, with_for_update=True)
    if rule is None:
        raise HTTPException(404, "Regla no encontrada.")
    return await _save(request, db, info, rule)


async def _save(
    request: Request, db: DB, info: auth.SessionInfo, rule: TrapRule | None
) -> Response:
    f = await _form(request)
    columns, definition, errors = _parse(f)
    if definition is None:
        return await _editor(request, db, info, f, rule=rule, errors=errors, status=422)
    action = "trap_rule.create" if rule is None else "trap_rule.update"
    was_active = bool(rule and rule.enabled)
    if rule is None:
        rule = TrapRule(created_by=info.user.id, **columns)
        db.add(rule)
    else:
        new_definition = definition.model_dump(mode="json")
        if new_definition != rule.definition or columns["trap_oid"] != rule.trap_oid:
            # what the old definition counted or opened must not serve the new one
            await trap_engine.retire(db, rule.id)
        for key, value in columns.items():
            setattr(rule, key, value)
        rule.updated_at = datetime.now(UTC)
    rule.definition = definition.model_dump(mode="json")
    rule.enabled = False  # saving never turns a rule on: activating is a separate, audited act
    await db.flush()
    await audit_action(
        request, db, action, object_type="trap_rule", object_id=rule.id,
        summary=f"Regla de trap «{rule.name}» guardada (inactiva)",
        after={"trap_oid": rule.trap_oid, "severity": rule.severity,
               "definition": rule.definition, "was_active": was_active},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"/m/alerting/trap-rules/{rule.id}?saved=1", status_code=303)


@pages.post("/trap-rules/{rule_id}/activate", dependencies=[CSRF])
async def rule_activate(request: Request, db: DB, info: RuleAdmin, rule_id: int) -> Response:
    return await _switch(request, db, info, rule_id, True)


@pages.post("/trap-rules/{rule_id}/deactivate", dependencies=[CSRF])
async def rule_deactivate(request: Request, db: DB, info: RuleAdmin, rule_id: int) -> Response:
    return await _switch(request, db, info, rule_id, False)


async def _switch(
    request: Request, db: DB, info: auth.SessionInfo, rule_id: int, enabled: bool
) -> Response:
    rule = await db.get(TrapRule, rule_id, with_for_update=True)
    if rule is None:
        raise HTTPException(404, "Regla no encontrada.")
    if enabled:
        try:
            problem = logic.overlap_problem(
                rule.trap_oid, logic.Definition.model_validate(rule.definition)
            )
        except ValueError:
            problem = None
        if problem:
            raise HTTPException(409, problem)
    rule.enabled = enabled
    if enabled:
        rule.activated_at, rule.activated_by = datetime.now(UTC), info.user.username[:64]
    await audit_action(
        request, db, "trap_rule.activate" if enabled else "trap_rule.deactivate",
        object_type="trap_rule", object_id=rule_id,
        summary=f"Regla de trap «{rule.name}» {'activada' if enabled else 'desactivada'}",
        after={"enabled": enabled},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"/m/alerting/trap-rules/{rule_id}?saved=1", status_code=303)


@pages.post("/trap-rules/{rule_id}/delete", dependencies=[CSRF])
async def rule_delete(request: Request, db: DB, info: RuleAdmin, rule_id: int) -> Response:
    rule = await db.get(TrapRule, rule_id, with_for_update=True)
    if rule is None:
        raise HTTPException(404, "Regla no encontrada.")
    if rule.enabled:
        raise HTTPException(409, "Desactive la regla antes de borrarla.")
    name = rule.name
    await db.delete(rule)
    await audit_action(
        request, db, "trap_rule.delete", object_type="trap_rule", object_id=rule_id,
        summary=f"Regla de trap «{name}» borrada (sus alarmas se conservan)",
    )  # fmt: skip
    await db.commit()
    return RedirectResponse("/m/alerting/trap-rules", status_code=303)
