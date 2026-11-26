"""The AI blocks of the home page: the general question and the summary. Web layer only."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from ztnms.core import audit
from ztnms.modules.ai import backend_config, chat, safety, tools
from ztnms.modules.ai.assistant import Reader, _context, _llm, report_json
from ztnms.web import audit as web_audit
from ztnms.web.app import render
from ztnms.web.deps import DB, csrf_protect, get_state

pages = APIRouter()
api = APIRouter()


SOURCE_LABELS = {
    "alert": "registro de alertas",
    "node": "inventario de nodos",
    "event": "registro de eventos",
    "sample": "muestras recolectadas",
    "monitored_item.last_text": "última lectura del ítem",
}
SOURCE_PAGES = {
    "alert": "/m/alerting/",
    "node": "/inventory/nodes",
    "event": "/events",
    "sample": "/inventory/nodes",
}


def readable(payload: dict[str, Any]) -> dict[str, Any]:
    """Every piece of evidence gets a readable source and a page to open it."""
    for item in payload["evidence"]:
        source = item["source"]
        item["source_label"] = SOURCE_LABELS.get(source, source)
        item["href"] = item["href"] or SOURCE_PAGES.get(source)
    return payload


def _number(value: str) -> int | None:
    return int(value) if value.isdigit() and 0 < int(value) < 2**31 else None


async def _choice(ctx: tools.Ctx, sitio: str, falla: str) -> chat.Choice:
    """The scope of the page's filter; an unknown or forbidden one falls back to what is allowed."""
    ask = chat.ChatAsk(question="resumen", site_id=_number(sitio), alert_id=_number(falla))
    try:
        choice, _ = await chat.choose(ctx, ask)
    except (chat.NotAllowedError, chat.NotFoundError):
        choice, _ = await chat.choose(ctx, chat.ChatAsk(question="resumen", site_id=ask.site_id))
    return choice


Param = Annotated[str, Query(max_length=12)]


@pages.get("/home/chat")
async def chat_box(
    request: Request, db: DB, info: Reader, sitio: Param = "", falla: Param = ""
) -> Response:
    """The empty chat for the current scope. Loading it never calls a model."""
    choice = await _choice(_context(request, db, info), sitio, falla)
    return render(
        request,
        "ai/_home_chat.html",
        info,
        scope=choice.label,
        site_id=choice.site.id if choice.site else None,
        alert_id=choice.alert.id if choice.alert else None,
        llm=await _llm(request, db),
    )


@pages.get("/home/summary")
async def summary_box(
    request: Request, db: DB, info: Reader, sitio: Param = "", falla: Param = ""
) -> Response:
    """The rule-based state of the current scope, computed now from saved data (no model)."""
    ctx = _context(request, db, info)
    choice = await _choice(ctx, sitio, falla)
    report = await chat.network_summary(ctx, choice)
    return render(
        request,
        "ai/_home_summary.html",
        info,
        report=readable(report_json(report)),
        scope=choice.label,
        computed=ctx.now,
    )


@api.post("/chat", dependencies=[Depends(csrf_protect)])
async def ask_chat(request: Request, db: DB, info: Reader, body: chat.ChatAsk) -> dict[str, Any]:
    ctx = _context(request, db, info)
    try:
        choice, needs = await chat.choose(ctx, body)
    except chat.NotAllowedError as exc:
        raise HTTPException(403, str(exc)) from None
    except chat.NotFoundError as exc:
        raise HTTPException(404, str(exc)) from None
    if needs:  # nothing was consulted yet: ask only for what is missing
        return {"status": "needs", "scope": choice.label, "needs": needs}
    backend = (
        await backend_config.resolve(db, get_state(request).settings)
        if body.mode == "agent"
        else None
    )
    report = await chat.answer(ctx, backend, choice, body)
    await audit.record(
        db,
        web_audit.actor(request),
        "ai.ask",
        object_type="node",
        object_id=choice.node.id if choice.node else None,
        summary="Pregunta desde Inicio",
        after={
            "question": safety.redact(body.question),
            "scope": choice.label,
            "filter": report.scope.get("filter_text"),
            "alert_id": body.alert_id,
            "provider": report.provider,
            "tools": report.tools,
            "denied": len(report.denied),
            "confidence": report.confidence,
            "rejected": len(report.rejected),
        },
    )
    await db.commit()
    return {
        "status": "answer",
        "filter_text": report.scope.get("filter_text"),
        "filter": report.scope.get("filter"),
        "link": report.scope.get("link"),
        "scope": choice.label,
        "at": ctx.now.isoformat(),
        "report": readable(report_json(report)),
    }
