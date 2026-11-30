"""Web layer of the operational assistant: permissions, audit and JSON of a report."""

from __future__ import annotations

import ipaddress
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import audit, auth
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.models import AiBackendConfig, Alert, Node
from ztnms.core.roles import UserRole
from ztnms.modules.ai import (
    agent,
    backend_config,
    briefing,
    engine,
    mcp_tools,
    safety,
    series_choice,
    tools,
)
from ztnms.modules.ai.model import CONFIDENCE, KIND_LABELS, LABELS, Report
from ztnms.web import audit as web_audit
from ztnms.web.app import render
from ztnms.web.deps import DB, csrf_protect, get_state, require_permission

Reader = Annotated[auth.SessionInfo, Depends(require_permission("ai.view"))]
pages = APIRouter()
api = APIRouter()


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: int | None = Field(default=None, ge=1, le=2147483647)
    item_id: int | None = Field(default=None, ge=1, le=2147483647)
    question: str = Field(default="", max_length=300)
    ospf_origin: str | None = Field(default=None, max_length=15)
    ospf_target: str | None = Field(default=None, max_length=15)
    mode: Literal["rules", "agent"] = "rules"  # «agent»: the model answers through the MCP tools


def _ipv4(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    try:
        return str(ipaddress.IPv4Address(value.strip()))
    except ValueError:
        raise HTTPException(422, "El router OSPF debe ser una dirección IPv4.") from None


def _context(request: Request, db: AsyncSession, info: auth.SessionInfo) -> tools.Ctx:
    state = get_state(request)
    return tools.Ctx(
        db=db,
        role=UserRole(info.user.role),
        permissions=state.permissions,
        modules=frozenset(state.modules.names),
        settings=state.settings,
    )


async def _llm(request: Request, db: AsyncSession) -> str | None:
    """Name of the agent's configured model (the selector offers it only then), else None."""
    backend = await backend_config.resolve(db, get_state(request).settings)
    return None if backend is None else f"{backend.name}:{backend.model}"


def report_json(report: Report) -> dict[str, Any]:
    ev = {e.id: e for e in report.evidence}
    return {
        "summary": report.summary,
        "confidence": report.confidence,
        "confidence_label": LABELS[report.confidence],
        "provider": report.provider,
        "scope": report.scope,
        "claims": [
            {
                "text": c.text,
                "kind": c.kind,
                "kind_label": KIND_LABELS[c.kind],
                "confidence": c.confidence,
                "confidence_label": LABELS[c.confidence],
                "section": c.section,
                "refs": list(c.refs),
            }
            for c in report.claims
        ],
        "evidence": [
            {
                "id": e.id,
                "tool": e.tool,
                "kind": e.kind,
                "kind_label": KIND_LABELS[e.kind],
                "text": e.text,
                "source": e.source,
                "at": e.at.isoformat() if e.at else None,
                "age_s": e.age_s,
                "age": tools.age_text(e.age_s),
                "fresh": e.fresh,
                "href": e.href,
                "suspicious": e.suspicious,
            }
            for e in ev.values()
        ],
        "missing": report.missing,
        "checks": [{"label": c.label, "href": c.href} for c in report.checks],
        "tools": report.tools,
        "denied": report.denied,
        "rejected": report.rejected,
    }


async def _run(request: Request, db: AsyncSession, info: auth.SessionInfo, body: Ask) -> Report:
    ctx = _context(request, db, info)
    scope = engine.Scope(
        body.node_id,
        body.item_id,
        safety.clean(body.question),
        _ipv4(body.ospf_origin),
        _ipv4(body.ospf_target),
    )
    if body.mode == "agent":
        backend = await backend_config.resolve(db, ctx.settings)
        report, _ = await agent.ask_agent(ctx, backend, body.question, node_id=body.node_id)
    else:
        report, _ = await engine.ask(ctx, scope)
    await audit.record(
        db,
        web_audit.actor(request),
        "ai.ask",
        object_type="node",
        object_id=body.node_id,
        summary="Consulta del asistente operacional",
        after={
            "question": safety.redact(body.question),
            "scope": scope.public(),
            "provider": report.provider,
            "tools": report.tools,
            "denied": len(report.denied),
            "confidence": report.confidence,
            "rejected": len(report.rejected),
            "refs": [
                {"id": e.id, "tool": e.tool, "source": e.source[:80], "href": e.href}
                for e in report.evidence
            ][:60],
        },
    )
    await db.commit()
    return report


async def _nodes(db: AsyncSession) -> list[Node]:
    rows = await db.execute(
        select(Node).where(Node.origin != "internal").order_by(Node.id).limit(300)
    )
    return list(rows.scalars())


def _number(value: str) -> int | None:
    value = value.strip()
    return int(value) if value.isdigit() and 0 < int(value) < 2**31 else None


async def _page(
    request: Request,
    db: AsyncSession,
    info: auth.SessionInfo,
    *,
    report: dict[str, Any] | None,
    values: dict[str, Any],
    alert_id: int | None = None,
    node_id: int | None = None,
) -> Response:
    """The question with its visible context (an alarm, a device or the network) and, folded, the
    detailed form: a device's whole evidence, one series and the OSPF route."""
    ctx = _context(request, db, info)
    inventory = ctx.can("core.inventory.view")
    nodes = await _nodes(db) if inventory else []
    alerts: list[Alert] = []
    picked: Alert | None = None
    if tools.denial(ctx, "alerts") is None:
        alerts = list(
            await db.scalars(
                select(Alert)
                .where(Alert.state != "resolved")
                .order_by(Alert.opened_at.desc())
                .limit(100)
            )
        )
        if alert_id:
            picked = await db.get(Alert, alert_id)
            if picked is not None and picked.id not in {a.id for a in alerts}:
                alerts.insert(0, picked)  # a resolved one reached from its own page
    node = await db.get(Node, node_id) if node_id and inventory and picked is None else None
    if node is not None and node.origin == "internal":
        node = None
    about = await db.get(Node, picked.node_id) if picked and picked.node_id else None
    series: list[series_choice.Choice] = []
    if inventory:
        series, _ = await series_choice.choices(db, series_choice.NETWORK, ctx.now)
    chat_query = urlencode({"falla": picked.id} if picked else {"nodo": node.id} if node else {})
    if node is not None:
        values.setdefault("node_id", node.id)
    return render(
        request,
        "ai/assistant.html",
        info,
        nodes=nodes,
        alerts=alerts,
        picked=picked,
        picked_node=about if inventory else None,
        node=node,
        missing_alert=bool(alert_id) and picked is None,
        chat_query=chat_query,
        series=series,
        report=report,
        form=values,
        llm=await _llm(request, db),
        can_configure=ctx.can("ai.configure"),
        labels=LABELS,
        levels=CONFIDENCE,
    )


@pages.get("/assistant")
async def form(
    request: Request, db: DB, info: Reader, alerta: str = "", nodo: str = "", node_id: str = ""
) -> Response:
    return await _page(
        request, db, info, report=None, values={},
        alert_id=_number(alerta), node_id=_number(nodo) or _number(node_id),
    )  # fmt: skip


@pages.post("/assistant", dependencies=[Depends(csrf_protect)])
async def answer(
    request: Request,
    db: DB,
    info: Reader,
    node_id: Annotated[str, Form()] = "",
    item_id: Annotated[str, Form()] = "",
    question: Annotated[str, Form(max_length=300)] = "",
    ospf_origin: Annotated[str, Form(max_length=15)] = "",
    ospf_target: Annotated[str, Form(max_length=15)] = "",
    mode: Annotated[str, Form(max_length=10)] = "rules",
) -> Response:
    body = Ask(
        node_id=_number(node_id),
        item_id=_number(item_id),
        question=question,
        ospf_origin=ospf_origin or None,
        ospf_target=ospf_target or None,
        mode="agent" if mode == "agent" else "rules",
    )
    report = await _run(request, db, info, body)
    return await _page(
        request, db, info, report=report_json(report), values=body.model_dump(),
        node_id=body.node_id,
    )  # fmt: skip


@api.post("/ask", dependencies=[Depends(csrf_protect)])
async def ask_api(request: Request, db: DB, info: Reader, body: Ask) -> dict[str, Any]:
    return report_json(await _run(request, db, info, body))


@api.post("/mcp", dependencies=[Depends(csrf_protect)])
async def mcp_endpoint(request: Request, db: DB, info: Reader) -> Response:
    """The MCP server over HTTP (JSON-RPC 2.0, one message per POST). Read-only tools only."""
    import json as _json

    ctx = _context(request, db, info)
    try:
        message = _json.loads(await request.body())
    except ValueError:
        return Response(
            _json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "JSON inválido"},
                }
            ),
            media_type="application/json",
            status_code=400,
        )
    reply = await mcp_tools.SERVER.handle(message, ctx)
    if isinstance(message, dict) and message.get("method") == "tools/call":
        raw = message.get("params")
        params: dict[str, Any] = raw if isinstance(raw, dict) else {}
        result: dict[str, Any] = (reply or {}).get("result") or {}
        refs = len((result.get("structuredContent") or {}).get("evidence", []))
        await audit.record(
            db,
            web_audit.actor(request),
            "ai.mcp",
            object_type="mcp_tool",
            summary="Llamada a una herramienta MCP",
            after={
                "tool": str(params.get("name"))[:40],
                "arguments": safety.redact(_json.dumps(params.get("arguments") or {}))[:300],
                "refs": refs,
            },
        )
        await db.commit()
    if reply is None:
        return Response(status_code=202)
    return Response(_json.dumps(reply, ensure_ascii=False), media_type="application/json")


# --- Backend settings (admin) ---------------------------------------------------------------

Configurer = Annotated[auth.SessionInfo, Depends(require_permission("ai.configure"))]


def _settings_page(
    request: Request,
    info: auth.SessionInfo,
    row: AiBackendConfig | None,
    *,
    values: dict[str, Any] | None = None,
    error: str | None = None,
    saved: bool = False,
    test: dict[str, Any] | None = None,
    status_code: int = 200,
) -> Response:
    env = get_state(request).settings
    shown = values or {
        "backend": row.backend if row else ("ollama" if env.ai_backend == "ollama" else "none"),
        "base_url": row.base_url if row else env.ai_ollama_url,
        "model": row.model if row else env.ai_model,
        "ack": row is not None and row.external_ack_at is not None,
    }
    return render(
        request,
        "ai/settings.html",
        info,
        row=row,
        v=shown,
        choices=backend_config.CHOICES,
        error=error,
        saved=saved,
        test=test,
        status_code=status_code,
    )


@pages.get("/settings")
async def settings_form(request: Request, db: DB, info: Configurer) -> Response:
    return _settings_page(
        request, info, await backend_config.load(db), saved=request.query_params.get("saved") == "1"
    )


@pages.post("/settings", dependencies=[Depends(csrf_protect)])
async def settings_save(request: Request, db: DB, info: Configurer) -> Response:
    form = await request.form()
    row = await backend_config.load(db)
    before = backend_config.snapshot(row)
    try:
        data = backend_config.parse_form(form)
        box = None
        try:
            box = SecretBox(get_state(request).settings.secret_key)
        except CryptoError:
            box = None
        saved = await backend_config.save(db, box, data, info.user.username)
    except backend_config.BackendFormError as exc:
        await db.rollback()
        row = await backend_config.load(db)  # the rollback expired the loaded row
        values = {
            "backend": str(form.get("backend") or "none"),
            "base_url": str(form.get("base_url") or ""),
            "model": str(form.get("model") or ""),
            "ack": form.get("ack_external") == "on",
        }
        return _settings_page(request, info, row, values=values, error=str(exc), status_code=422)
    await web_audit.audit_action(
        request,
        db,
        "ai.backend.update",
        object_type="ai_backend",
        object_id=1,
        summary="Motor del asistente actualizado",
        before=before,
        after=backend_config.snapshot(saved),
    )
    await db.commit()
    return RedirectResponse("/m/ai/settings?saved=1", status_code=303)


@pages.post("/settings/test", dependencies=[Depends(csrf_protect)])
async def settings_test(request: Request, db: DB, info: Configurer) -> Response:
    ok, message = await backend_config.test(db, get_state(request).settings)
    await web_audit.audit_action(
        request,
        db,
        "ai.backend.test",
        object_type="ai_backend",
        object_id=1,
        summary=f"Prueba del motor del asistente: {'ok' if ok else 'sin respuesta'}",
    )
    await db.commit()
    return _settings_page(
        request, info, await backend_config.load(db), test={"ok": ok, "message": message}
    )


# --- Proactive briefing ---------------------------------------------------------------------------


def _period(value: str) -> int:
    hours = int(value) if value.isdigit() else 0
    return hours if hours in briefing.PERIODS else briefing.EVENT_HOURS


async def _briefing(
    request: Request, db: AsyncSession, info: auth.SessionInfo, hours: int
) -> Report:
    ctx = _context(request, db, info)
    state: str | None = None
    if ctx.role.at_least(UserRole.ADMIN):
        row = await backend_config.load(db)
        backend = await backend_config.resolve(db, ctx.settings)
        origin = "configuración de la web" if row else "variables de entorno"
        state = (
            f"Asistente con modelo: {backend.name}:{backend.model} ({origin})."
            if backend is not None
            else f"Asistente sin modelo configurado ({origin}): responde con reglas."
        )
    return await briefing.build(ctx, assistant_state=state, hours=hours)


@pages.get("/briefing")
async def briefing_page(request: Request, db: DB, info: Reader, horas: str = "") -> Response:
    hours = _period(horas)
    report = await _briefing(request, db, info, hours)
    await audit.record(
        db,
        web_audit.actor(request),
        "ai.briefing",
        object_type="user",
        object_id=info.user.id,
        summary="Resumen de inicio consultado",
        after={
            "claims": len(report.claims),
            "from_login": request.query_params.get("login") == "1",
        },
    )
    await db.commit()
    return render(
        request, "ai/briefing.html", info, report=report_json(report), hours=hours,
        periods=briefing.PERIODS, at=datetime.now(UTC),
    )  # fmt: skip


@api.get("/briefing")
async def briefing_api(request: Request, db: DB, info: Reader, horas: str = "") -> dict[str, Any]:
    return report_json(await _briefing(request, db, info, _period(horas)))
