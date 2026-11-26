"""The AI blocks of the home page: the general question and the summary. Web layer only."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from ztnms.core import audit
from ztnms.core.models import Site
from ztnms.modules.ai import backend_config, chat, safety
from ztnms.modules.ai.assistant import Reader, _briefing, _context, _llm, report_json
from ztnms.web import audit as web_audit
from ztnms.web.app import render
from ztnms.web.deps import DB, csrf_protect, get_state

pages = APIRouter()
api = APIRouter()


@pages.get("/home/chat")
async def chat_box(
    request: Request, db: DB, info: Reader, sitio: str = Query(default="", max_length=12)
) -> Response:
    """The empty chat for the current site filter. Loading it never calls a model."""
    site = await db.get(Site, int(sitio)) if sitio.isdigit() and 0 < int(sitio) < 2**31 else None
    return render(request, "ai/_home_chat.html", info, site=site, llm=await _llm(request, db))


@pages.get("/home/summary")
async def summary_box(request: Request, db: DB, info: Reader) -> Response:
    """The rule-based summary, computed now from saved data (no model)."""
    ctx = _context(request, db, info)
    report = await _briefing(request, db, info)
    return render(
        request, "ai/_home_summary.html", info, report=report_json(report), computed=ctx.now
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
        "scope": choice.label,
        "at": ctx.now.isoformat(),
        "report": report_json(report),
    }
