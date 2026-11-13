"""POP mnemonic extraction rules (ADR-037/040): list, edit and preview. Editable data, not code."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from ztnms.core import auth, nemonico_rules
from ztnms.core.models import NemonicoRule
from ztnms.core.roles import UserRole
from ztnms.web.app import render
from ztnms.web.audit import audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

router = APIRouter(prefix="/inventory/pops/rules")
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.view"))]
Editor = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.edit"))]


async def _form(request: Request) -> dict[str, str]:
    return {k: v for k, v in (await request.form()).items() if isinstance(v, str)}


def _snap(rule: NemonicoRule) -> dict[str, Any]:
    return {
        c: getattr(rule, c)
        for c in (
            "position",
            "name",
            "enabled",
            "match_vendor",
            "match_role",
            "strategy",
            "separator",
            "segment_from_end",
            "pattern",
            "validate_pattern",
        )
    }


async def _page(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: Any
) -> Response:
    state = get_state(request)
    rules = await nemonico_rules.load_rules(db, only_enabled=False)
    qp = request.query_params
    preview = None
    if qp.get("hostname") or qp.get("column"):
        preview = nemonico_rules.extract(
            [r for r in rules if r.enabled],
            hostname=qp.get("hostname"),
            vendor=qp.get("vendor"),
            role=qp.get("role"),
            column=qp.get("column"),
        )
    return render(
        request,
        "inventory/pop_rules.html",
        info,
        rules=rules,
        preview=preview,
        strategies=nemonico_rules.STRATEGIES,
        can_edit=UserRole(info.user.role).at_least(state.permissions["core.inventory.edit"]),
        status_code=status_code,
        **ctx,
    )


@router.get("")
async def rules_page(request: Request, db: DB, info: Viewer) -> Response:
    return await _page(request, db, info)


@router.get("/{rule_id}")
async def rule_edit(request: Request, db: DB, info: Editor, rule_id: int) -> Response:
    rule = await db.get(NemonicoRule, rule_id)
    if rule is None:
        raise HTTPException(404, "Regla no encontrada.")
    return await _page(request, db, info, editing=rule)


@router.post("", dependencies=[CSRF])
async def rule_save(request: Request, db: DB, info: Editor) -> Response:
    form = await _form(request)
    rule_id = int(form["id"]) if form.get("id", "").isdigit() else None
    existing = await db.get(NemonicoRule, rule_id) if rule_id else None
    if rule_id and existing is None:
        raise HTTPException(404, "Regla no encontrada.")
    before = _snap(existing) if existing else None
    try:
        fields: dict[str, Any] = {
            "name": form.get("name", "").strip(),
            "strategy": form.get("strategy", ""),
            "separator": form.get("separator", "-") or "-",
            "segment_from_end": int(form.get("segment_from_end") or 1),
            "pattern": form.get("pattern", "").strip() or None,
            "validate_pattern": form.get("validate_pattern", "").strip(),
        }
        nemonico_rules.check_rule(**fields)
        rule = existing or NemonicoRule()
        for key, value in fields.items():
            setattr(rule, key, value)
        rule.match_vendor = form.get("match_vendor", "").strip() or None
        rule.match_role = form.get("match_role", "").strip() or None
        rule.enabled = form.get("enabled") == "1"
        rule.position = int(form.get("position") or 100)
        rule.notes = form.get("notes", "").strip()[:300] or None
        if existing is None:
            db.add(rule)
        await db.flush()
    except (nemonico_rules.RuleError, ValueError) as exc:
        await db.rollback()
        return await _page(request, db, info, error=str(exc), editing=existing, status_code=400)
    after = _snap(rule)
    await audit_action(
        request,
        db,
        "pop_rule.save",
        object_type="nemonico_rule",
        object_id=rule.id,
        summary=f"Regla de nemónico «{rule.name}» guardada",
        before=before,
        after=after,
    )
    await db.commit()
    return RedirectResponse("/inventory/pops/rules?saved=1", status_code=303)


@router.post("/{rule_id}/delete", dependencies=[CSRF])
async def rule_delete(request: Request, db: DB, info: Editor, rule_id: int) -> Response:
    rule = await db.get(NemonicoRule, rule_id)
    if rule is None:
        raise HTTPException(404, "Regla no encontrada.")
    snap = _snap(rule)
    await db.delete(rule)
    await audit_action(
        request,
        db,
        "pop_rule.delete",
        object_type="nemonico_rule",
        object_id=rule_id,
        summary=f"Regla de nemónico «{snap['name']}» borrada",
        before=snap,
    )
    await db.commit()
    return RedirectResponse("/inventory/pops/rules?deleted=1", status_code=303)
