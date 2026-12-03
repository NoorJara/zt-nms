# ruff: noqa: E501
"""Which device a question is about, and what was already tried by console (ADR-104).

Nothing here talks to a device. A request that could open a session («Diagnostica X ahora», «CPU
actual de X») is answered with the discrepancy, and nothing runs, when the words name a device other
than the one selected in the chat (or the alarm), or words that are not recognized. «¿Se intentó por
consola?» is answered only from the diagnosis stored for that episode.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import select

from ztnms.core.alert_query import plain
from ztnms.core.models import Alert, Node, NodeDiagnosis
from ztnms.modules.ai import live, safety, tools
from ztnms.modules.ai.model import INSUFFICIENT, OBSERVED, UNKNOWN, Claim, Report

NO_ATTEMPT = "No consta un intento de consola SAFE en este episodio"
# outcomes that mean the executor never opened the line
_NOT_OPENED = {"no_console", "not_configured", "refused", "unavailable", "busy"}

_HISTORY = re.compile(
    r"\b(intento|intentaron|intentado|probo|probaron|probado|se uso|usaron|usado|abrio|abrieron|"
    r"abierto|entro|entraron|accedio|accedieron|llego|hubo|ejecuto|ejecutaron|conecto|conectaron|"
    r"consta)\b"
)
_ORDER = re.compile(
    r"\bdiagnostic(a|ar|ame|alo|ala|que)\b|\b(haz|hace|ejecuta|corre|lanza|realiza)\b.*\bdiagnostico\b"
)
# the words a request is made of: anything else may be the name of a device
_WORDS = frozenset("""a ahora al actual actualmente algun alguna antes aqui automatico cual cuanta cuanto como con
    consola consta cpu cuando dame de del diagnostica diagnosticame diagnosticar diagnosticalo
    diagnosticala diagnostico diagnostique dime el en entro entraron episodio equipo es esa ese esta
    estan este esto favor fue ha haz han hay haya hizo hubo intentado intentaron intento la las le
    linea lo los me mide mismo momento muestra muestrame necesito no nodo o para pasa por porcentaje
    probado probaron probo procesador puede puedes podrias que quiero responde safe se serie si su
    tiene tuvo un una uso usado usaron valor ver vez y ya abrio abrieron abierto accedio accedieron
    llego ejecuta ejecuto ejecutaron conecto conectaron corre lanza realiza hace alarma alerta""".split())  # fmt: skip  # noqa: SIM905


def history_asked(question: str) -> bool:
    """«¿Se intentó por consola?»: a question about the past, never an order to connect."""
    text = plain(question)
    return bool(re.search(r"\bconsola\b", text)) and bool(_HISTORY.search(text))


def _spoken(name: str, text: str) -> bool:
    return len(name) > 2 and bool(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text))


def _aliases(node: Node) -> Iterable[str]:
    for value in (node.shown_name, node.display_name, node.sys_name, str(node.mgmt_ip)):
        if value:
            yield plain(value)


def requested(
    question: str, selected: Node | None, nodes: list[Node], *, history: bool, runs: bool
) -> tuple[list[Node], list[str]]:
    """(other devices named, words that may name a device and match none).

    ``runs``: the words would connect to the selected device if nothing stopped them, so every word
    outside the closed vocabulary counts. Otherwise only an order («diagnostica …») is that strict,
    and the rest of the questions only stop at something written like a device name."""
    text = plain(question)
    others = [
        n
        for n in nodes
        if (selected is None or n.id != selected.id)
        and any(_spoken(plain(v), text) for v in (n.shown_name or "", str(n.mgmt_ip)) if v)
    ]
    rest = re.sub(r"#\s*\d+", " ", text)
    known = [a for n in ([selected] if selected else []) + others for a in _aliases(n)]
    for alias in sorted(set(known), key=len, reverse=True):
        rest = re.sub(rf"(?<![\w-]){re.escape(alias)}(?![\w-])", " ", rest)
    words = [w.strip(".-_") for w in re.findall(r"[\w.:-]+", rest)]
    left = [w.strip(":") for w in words if w.strip(":") and w.strip(":") not in _WORDS]
    strict = not history and (runs or bool(_ORDER.search(text)))
    if not strict:
        left = [w for w in left if re.search(r"[\d_-]|\w\.\w", w)]
    return others, left[:5]


async def _episode(ctx: tools.Ctx, node: Node) -> Alert | None:
    """The device's silent-node alarm: the open one, else the last one."""
    return (
        await ctx.db.execute(
            select(Alert)
            .where(Alert.node_id == node.id, Alert.detail["metric"].astext == "node.status")
            .order_by((Alert.state != "resolved").desc(), Alert.opened_at.desc(), Alert.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def history(ctx: tools.Ctx, node: Node | None, alert: Alert | None) -> Report:
    """What the stored diagnosis of the episode says about the console. Reads only."""
    report = Report(scope={"chat": True}, summary="", provider="rules")
    report.tools = ["diagnosis"]
    if not ctx.can("core.inventory.view"):
        report.denied.append("Su rol no permite consultar los diagnósticos de equipos.")
        report.summary = report.denied[0]
        report.claims.append(Claim(report.summary, UNKNOWN, INSUFFICIENT))
        return report
    if alert is None and node is not None and not tools.denial(ctx, "alerts"):
        alert = await _episode(ctx, node)
    row = None
    if alert is not None:
        row = (
            await ctx.db.execute(select(NodeDiagnosis).where(NodeDiagnosis.alert_id == alert.id))
        ).scalar_one_or_none()
        if node is None and alert.node_id:
            node = await ctx.db.get(Node, alert.node_id)
        state = "resuelta" if alert.state == "resolved" else "abierta"
        episode = f"Episodio consultado: alarma #{alert.id} ({state}), abierta el {alert.opened_at:%Y-%m-%d %H:%M} UTC."
        report.scope.update(alert_id=alert.id, link=f"/m/alerting/alert/{alert.id}")
        report.scope["filter_text"] = episode
    else:
        report.scope["filter_text"] = (
            "No hay un episodio de equipo sin respuesta guardado para este contexto."
        )
    attempts = [a for a in (row.attempts or []) if a.get("route") == "safe"] if row else []
    opened = [a for a in attempts if a.get("outcome") not in _NOT_OPENED]
    shown = opened or attempts
    refs: list[str] = []
    words = ""
    for a in shown:
        at = datetime.fromisoformat(a["at"]) if a.get("at") else None
        detail = safety.clean(str(a.get("detail") or ""))
        words = (
            f"{live._outcome(a['outcome'])} — {detail}"
            + (f" · {safety.clean(str(a['via']))}" if a.get("via") else "")
            + (f" · {at:%Y-%m-%d %H:%M:%S} UTC" if at else "")
        )
        ev = ctx.ev(
            "diagnosis", OBSERVED, f"consola SAFE: {words}", "diagnosis.attempt", at,
            href=f"/inventory/nodes/{node.id}" if node else None,
            suspicious=safety.looks_like_instruction(str(a.get("detail") or "")),
        )  # fmt: skip
        report.evidence.append(ev)
        refs.append(ev.id)
    if opened:
        report.summary = f"Sí consta un intento de consola SAFE en este episodio: {words}."
        report.claims.append(Claim(report.summary, OBSERVED, "confirmed", tuple(refs)))
    else:
        report.summary = f"{NO_ATTEMPT}."
        report.claims.append(Claim(report.summary, UNKNOWN, INSUFFICIENT, tuple(refs)))
        why = ""
        if attempts:
            why = f"El registro indica que la línea no se abrió: {words}."
        elif row is not None and row.status in ("pending", "running"):
            why = "El diagnóstico de este episodio todavía no ha terminado."
        elif row is not None and row.reached_by:
            why = f"El diagnóstico guardado muestra que el equipo respondió por {live._label(row.reached_by)}."
        if why:
            report.missing.append(why)
    if node is not None:
        manual = (
            await ctx.db.execute(
                select(NodeDiagnosis)
                .where(NodeDiagnosis.node_id == node.id, NodeDiagnosis.alert_id.is_(None))
                .order_by(NodeDiagnosis.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if manual is not None:
            report.missing.append(
                f"Hay además diagnósticos pedidos a mano para {tools.node_name(node)} (el último, "
                f"{manual.created_at:%Y-%m-%d %H:%M} UTC), que no pertenecen a un episodio: "
                "véalos en la ficha del equipo."
            )
    report.missing.append("Esta consulta solo leyó registros guardados: no abrió ninguna sesión.")
    report.confidence = "confirmed" if opened else INSUFFICIENT
    return report


__all__ = ["NO_ATTEMPT", "history", "history_asked", "requested"]
