"""The question to the AI on the home page. Web layer only."""

from __future__ import annotations

import functools
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from ztnms import i18n
from ztnms.core import audit
from ztnms.core.models import Node
from ztnms.modules.ai import analysis, backend_config, brief, chat, explain, live, safety, tools
from ztnms.modules.ai.assistant import Reader, _context, _llm, report_json
from ztnms.modules.ai.inference import InferenceError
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
    "trap": "trap recibido",
    "mib": "MIB cargada",
    "traprule": "regla de trap",
    "alert.update": "actualización de la alarma",
    "alert.condition": "evaluación de lo guardado",
    "poll.ok": "sondeo registrado",
    "poll.failed": "sondeo registrado",
    "poll.none": "registro de sondeos",
    "trap.last": "trap recibido",
    "node.mon_status": "estado de sondeo del nodo",
    "console.read": "lectura por consola SAFE",
    "diagnosis.attempt": "intento del diagnóstico",
}
SOURCE_PAGES = {
    "alert": "/m/alerting/",
    "node": "/inventory/nodes",
    "event": "/events",
    "sample": "/inventory/nodes",
}


def _translated(handler: Any) -> Any:
    """The chat answers JSON that the browser draws: say it in the language of the interface."""

    @functools.wraps(handler)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        return i18n.translate_json(await handler(*args, **kwargs))

    return wrapper


def readable(payload: dict[str, Any]) -> dict[str, Any]:
    """Every piece of evidence gets a readable source and a page to open it."""
    for item in payload["evidence"]:
        source = item["source"]
        item["source_label"] = SOURCE_LABELS.get(source, source)
        item["href"] = item["href"] or SOURCE_PAGES.get(source)
    return payload


def _number(value: str) -> int | None:
    return int(value) if value.isdigit() and 0 < int(value) < 2**31 else None


# questions the rules answer without a model, offered for the scope on screen
ASSISTANT_VIEW = "asistente"  # the question first, the answer brief and explained


async def _choice(ctx: tools.Ctx, sitio: str, falla: str, nodo: str = "") -> chat.Choice:
    """The scope of the page's filter; an unknown or forbidden one falls back to what is allowed."""
    ask = chat.ChatAsk(
        question="contexto", site_id=_number(sitio), alert_id=_number(falla),
        node_id=_number(nodo),
    )  # fmt: skip
    try:
        choice, _ = await chat.choose(ctx, ask)
    except (chat.NotAllowedError, chat.NotFoundError):
        fallback = chat.ChatAsk(question="contexto", site_id=ask.site_id)
        choice, _ = await chat.choose(ctx, fallback)
    return choice


Param = Annotated[str, Query(max_length=12)]


@pages.get("/home/chat")
async def chat_box(
    request: Request,
    db: DB,
    info: Reader,
    sitio: Param = "",
    falla: Param = "",
    ver: Param = "",
    nodo: Param = "",
    vista: Param = "",
) -> Response:
    """The chat for the current context; with an alarm picked, it starts with what happened.
    Loading it never calls a model."""
    ctx = _context(request, db, info)
    choice = await _choice(ctx, sitio, falla, nodo)
    happened = await brief.of_alert(ctx, choice.alert) if choice.alert is not None else None
    keep = {"ver": ver} if ver in ("abiertas", "actividad") else {}
    site = _number(sitio)
    without = {**keep, **({"sitio": str(site)} if site else {})}
    assistant_view = vista == ASSISTANT_VIEW
    return render(
        request,
        "ai/_home_chat.html",
        info,
        scope=choice.label,
        site_id=choice.site.id if choice.site else None,
        alert_id=choice.alert.id if choice.alert else None,
        node_id=choice.node.id if choice.node and choice.alert is None else None,
        assistant_view=assistant_view,
        brief=happened,
        unpick="/?" + urlencode(without) + "#home-chat",
        whole="/?" + urlencode(keep) + "#home-chat",
        llm=await _llm(request, db),
    )


@api.post("/chat", dependencies=[Depends(csrf_protect)])
@_translated
async def ask_chat(request: Request, db: DB, info: Reader, body: chat.ChatAsk) -> dict[str, Any]:
    ctx = _context(request, db, info)
    try:
        choice, needs = await chat.choose(ctx, body)
    except chat.NotAllowedError as exc:
        raise HTTPException(403, str(exc)) from None
    except chat.NotFoundError as exc:
        raise HTTPException(404, str(exc)) from None
    if choice.conflict is not None:  # another device was asked for: nothing runs, nothing opens
        await audit.record(
            db,
            web_audit.actor(request),
            "ai.target_conflict",
            object_type="node",
            object_id=choice.node.id if choice.node else None,
            summary="Destino sin confirmar: no se abrió ninguna conexión",
            after={
                "question": safety.redact(body.question),
                "alert_id": body.alert_id,
                **choice.conflict,
            },
        )
        await db.commit()
        return {"status": "conflict", "scope": choice.label, "conflict": choice.conflict}
    if choice.proposal is not None:  # writing never connects: the page offers the button
        return {"status": "confirm", "scope": choice.label, "proposal": choice.proposal}
    if needs:  # nothing was consulted yet: ask only for what is missing
        return {"status": "needs", "scope": choice.label, "needs": needs}
    backend = (
        await backend_config.resolve(db, get_state(request).settings)
        if body.mode == "agent"
        else None
    )
    ctx.actor = web_audit.actor(request)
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
    how = report.scope.get("how") or explain.of_report(
        report, searched=bool(report.scope.get("docs_searched")) or "docs" in report.tools
    )
    return {
        "status": "answer",
        "how": explain.with_engine(how, report, backend.name if backend else None),
        "filter_text": report.scope.get("filter_text"),
        "filter": report.scope.get("filter"),
        "link": report.scope.get("link"),
        "scope": choice.label,
        "alert_id": report.scope.get("alert_id"),
        "diagnosis": report.scope.get("diagnosis"),
        "analysis": report.scope.get("analysis"),
        "at": ctx.now.isoformat(),
        "report": readable(report_json(report)),
    }


class DiagnoseAsk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: int = Field(ge=1, le=2147483647)
    ip: str = Field(max_length=45)  # the one shown on the button
    goal: Literal["full", "cpu"]
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{16,64}$")


@api.post("/chat/diagnose", dependencies=[Depends(csrf_protect)])
@_translated
async def confirm_diagnosis(
    request: Request, db: DB, info: Reader, body: DiagnoseAsk
) -> dict[str, Any]:
    """The only way the chat connects to a device: the click on a button that names it."""
    ctx = _context(request, db, info)
    ctx.actor = web_audit.actor(request)
    denied = tools.denial(ctx, "console")
    if denied or not ctx.can("core.inventory.view"):
        raise HTTPException(403, denied or "Su rol no permite ver equipos.")
    node = await db.get(Node, body.node_id)
    if node is None or node.origin == "internal":
        raise HTTPException(404, "El equipo elegido ya no existe.")
    if str(node.mgmt_ip) != body.ip:
        raise HTTPException(409, "La IP del equipo cambió: pida el diagnóstico otra vez.")
    try:
        report = await live.confirmed(ctx, node, body.goal, body.token)
    except live.NotRunError as exc:
        raise HTTPException(403, str(exc)) from None
    how = explain.of_report(report, searched=False)
    return {
        "status": "answer",
        "how": explain.with_engine(how, report, None),
        "scope": f"Equipo {node.shown_name or node.mgmt_ip}",
        "filter_text": None, "filter": None, "link": None, "alert_id": None,
        "diagnosis": None, "analysis": None,
        "at": ctx.now.isoformat(),
        "report": readable(report_json(report)),
    }  # fmt: skip


class AnalyzeAsk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alert_id: int = Field(ge=1, le=2147483647)


@api.post("/analyze", dependencies=[Depends(csrf_protect)])
@_translated
async def analyze_alert(request: Request, db: DB, info: Reader, body: AnalyzeAsk) -> dict[str, Any]:
    """The model's reading of the picked alarm: one call, only when the operator asks for it."""
    ctx = _context(request, db, info)
    try:
        choice, _ = await chat.choose(
            ctx, chat.ChatAsk(question="analizar", alert_id=body.alert_id)
        )
    except chat.NotAllowedError as exc:
        raise HTTPException(403, str(exc)) from None
    except chat.NotFoundError as exc:
        raise HTTPException(404, str(exc)) from None
    assert choice.alert is not None  # noqa: S101 - ``choose`` found it or raised
    backend = await backend_config.resolve(db, get_state(request).settings)
    report = None
    reason = "no hay un modelo configurado"
    if backend is not None:
        try:
            report = await analysis.analyze(ctx, backend, choice.alert)
        except InferenceError as exc:
            reason = str(exc)
    await audit.record(
        db,
        web_audit.actor(request),
        "ai.ask",
        object_type="node",
        object_id=choice.alert.node_id,
        summary="Análisis con IA desde Inicio",
        after={
            "alert_id": body.alert_id,
            "provider": report.provider if report else None,
            "failed": None if report else reason,
            "rejected": report.scope["analysis"]["dropped_count"] if report else 0,
        },
    )
    await db.commit()
    if report is None:
        return {"status": "unavailable", "alert_id": body.alert_id, "reason": reason}
    return {
        "status": "analysis",
        "how": explain.with_engine(report.scope["how"], report, backend.name if backend else None),
        "alert_id": body.alert_id,
        "analysis": report.scope["analysis"],
    }


def _catalog_only() -> None:  # never called: lets the extractor harvest the source labels
    i18n.translate_text("MIB cargada")
    i18n.translate_text("actualización de la alarma")
    i18n.translate_text("estado de sondeo del nodo")
    i18n.translate_text("evaluación de lo guardado")
    i18n.translate_text("intento del diagnóstico")
    i18n.translate_text("inventario de nodos")
    i18n.translate_text("lectura por consola SAFE")
    i18n.translate_text("muestras recolectadas")
    i18n.translate_text("registro de alertas")
    i18n.translate_text("registro de eventos")
    i18n.translate_text("registro de sondeos")
    i18n.translate_text("regla de trap")
    i18n.translate_text("sondeo registrado")
    i18n.translate_text("trap recibido")
    i18n.translate_text("última lectura del ítem")
