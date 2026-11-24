"""Web layer of the operational assistant: permissions, audit and JSON of a report."""

from __future__ import annotations

import ipaddress
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import audit, auth
from ztnms.core.models import Node
from ztnms.core.roles import UserRole
from ztnms.modules.ai import agent, engine, inference, mcp_tools, safety, tools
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


def _llm_ready(request: Request) -> bool:
    """True when the agent's model is configured (the selector offers it only then)."""
    return inference.backend_from(get_state(request).settings) is not None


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
        backend = inference.backend_from(ctx.settings)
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


@pages.get("/assistant")
async def form(request: Request, db: DB, info: Reader) -> Response:
    ctx = _context(request, db, info)
    nodes = await _nodes(db) if ctx.can("core.inventory.view") else []
    return render(
        request,
        "ai/assistant.html",
        info,
        nodes=nodes,
        report=None,
        form={},
        llm=_llm_ready(request),
        labels=LABELS,
        levels=CONFIDENCE,
    )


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
    def number(value: str) -> int | None:
        return int(value) if value.strip().isdigit() and 0 < int(value) < 2**31 else None

    body = Ask(
        node_id=number(node_id),
        item_id=number(item_id),
        question=question,
        ospf_origin=ospf_origin or None,
        ospf_target=ospf_target or None,
        mode="agent" if mode == "agent" else "rules",
    )
    report = await _run(request, db, info, body)
    ctx = _context(request, db, info)
    nodes = await _nodes(db) if ctx.can("core.inventory.view") else []
    return render(
        request,
        "ai/assistant.html",
        info,
        nodes=nodes,
        report=report_json(report),
        form=body.model_dump(),
        llm=_llm_ready(request),
        labels=LABELS,
        levels=CONFIDENCE,
    )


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
