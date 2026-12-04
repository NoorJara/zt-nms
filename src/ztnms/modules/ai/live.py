# ruff: noqa: E501
"""«CPU actual de X» and «Diagnostica X ahora»: the chat asks the SAME executor the alarms use (ADR-095).

``modules.cli.diagnosis`` picks the way (ICMP/SNMP, then SSH or Telnet on the management IP, then the
node's SAFE line only if those fail), proves the identity of a SAFE line before it sends anything and
records every attempt. This module only turns a question into a diagnosis and its result into an
answer with the time, the way used and the attempts; it never talks to a device itself.
"""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from ztnms.core import audit
from ztnms.core import diagnosis as store
from ztnms.core.models import AuditLog, Node, NodeDiagnosis
from ztnms.modules.ai import safety, tools
from ztnms.modules.ai.model import (
    INSUFFICIENT,
    OBSERVED,
    UNKNOWN,
    Claim,
    Report,
    verify,
)
from ztnms.modules.ai.reach import at_words

# closed list: a question word -> what the executor is asked for
METRICS = {"cpu": ("CPU", "cpu")}
_ASKED = {"cpu": re.compile(r"\b(cpu|procesador)\b", re.I)}
_DIAGNOSE = re.compile(r"\bdiagn[oó]stic\w*", re.I)
_OTHER = re.compile(r"\b(alarmas?|alertas?|fallas?|interfaz|interface|ospf|traps?)\b", re.I)


def metric_asked(question: str) -> str | None:
    """The metric a question asks for, only when it is a plain «how much is X on that node»."""
    for metric, pattern in _ASKED.items():
        if pattern.search(question) and not _OTHER.search(question):
            return metric
    return None


def diagnose_asked(question: str) -> bool:
    return bool(_DIAGNOSE.search(question)) and not _OTHER.search(question)


def goal_of(question: str) -> str | None:
    """``cpu`` for a value, ``full`` for «diagnostica», None when the question is another one."""
    if diagnose_asked(question):
        return "full"
    return "cpu" if metric_asked(question) else None


def _when(ctx: tools.Ctx, at: datetime | None) -> str:
    if at is None:
        return "sin hora registrada"
    return f"{at_words(at)} ({tools.age_text(max(0, int((ctx.now - at).total_seconds())))})"


class NotRunError(RuntimeError):
    """The diagnosis could not be started (permission, no database): the message says why."""


async def run_for_node(
    ctx: tools.Ctx, node: Node, goal: str, *, origin: str = "chat", reuse_s: int = 0
) -> tuple[NodeDiagnosis, bool]:
    """THE way a diagnosis is asked for on demand (the chat and the MCP tool share it).

    Returns the saved diagnosis and whether it is a recent one that was reused (only when
    ``reuse_s`` > 0: a caller that may be called in a loop does not reopen a console line each time).
    The alarm's own diagnosis runs in the worker with the same executor (``cli.diagnosis.run``)."""
    from datetime import datetime as dt

    from ztnms.modules.cli import diagnosis as executor

    denied = tools.denial(ctx, "console")
    if denied or ctx.settings is None or ctx.db.bind is None:
        raise NotRunError(denied or "sin acceso a la base de datos")
    factory = async_sessionmaker(ctx.db.bind, expire_on_commit=False)
    if reuse_s > 0:
        async with factory() as db:
            recent = (
                await db.execute(
                    select(NodeDiagnosis)
                    .where(
                        NodeDiagnosis.node_id == node.id,
                        NodeDiagnosis.goal == goal,
                        NodeDiagnosis.status == "done",
                        NodeDiagnosis.finished_at > dt.now(UTC) - timedelta(seconds=reuse_s),
                    )
                    .order_by(NodeDiagnosis.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if recent is not None:
                return recent, True
    async with factory() as db:
        row = await store.create_adhoc(db, node.id, origin=origin, goal=goal)
        row_id = row.id
        await db.commit()
    await executor.run(factory, ctx.settings, row_id, actor=ctx.actor)
    async with factory() as db:
        saved = await db.get(NodeDiagnosis, row_id)
        assert saved is not None  # noqa: S101 - just run
        return saved, False


CONFIRMED = "ai.diagnose_confirmed"
_WAIT_S = 180


async def confirmed(ctx: tools.Ctx, node: Node, goal: str, token: str) -> Report:
    """The operator clicked «Confirmar diagnóstico de …»: run it once on that device id.

    ``token`` names the button that was clicked. Under a lock per device, a second click (or a
    second tab while one is running) gets the SAME diagnosis instead of another session."""
    denied = tools.denial(ctx, "console")
    if denied or ctx.settings is None or ctx.db.bind is None or ctx.actor is None:
        raise NotRunError(denied or "sin acceso a la base de datos")
    from ztnms.modules.cli import diagnosis as executor

    factory = async_sessionmaker(ctx.db.bind, expire_on_commit=False)
    ip = str(node.mgmt_ip)  # the one on the button: the caller checked it
    async with factory() as db:
        await db.execute(
            select(func.pg_advisory_xact_lock(func.hashtext(f"chat-diagnosis:{node.id}")))
        )
        earlier = (
            await db.execute(
                select(AuditLog.after["diagnosis_id"].as_integer())
                .where(
                    AuditLog.action == CONFIRMED,
                    AuditLog.object_id == str(node.id),
                    AuditLog.after["button"].astext == token,
                    AuditLog.after["goal"].astext == goal,
                    AuditLog.after["ip"].astext == ip,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        row = await db.get(NodeDiagnosis, earlier) if earlier else None
        if row is None:
            row = (
                await db.execute(
                    select(NodeDiagnosis)
                    .where(
                        NodeDiagnosis.node_id == node.id,
                        NodeDiagnosis.origin == "chat",
                        NodeDiagnosis.goal == goal,
                        NodeDiagnosis.status == "running",
                        NodeDiagnosis.started_at > datetime.now(UTC) - timedelta(seconds=_WAIT_S),
                        # only one confirmed for this same address can be joined
                        NodeDiagnosis.id.in_(
                            select(AuditLog.after["diagnosis_id"].as_integer()).where(
                                AuditLog.action == CONFIRMED,
                                AuditLog.object_id == str(node.id),
                                AuditLog.after["ip"].astext == ip,
                            )
                        ),
                    )
                    .order_by(NodeDiagnosis.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        new = row is None
        if row is None:
            row = await store.create_adhoc(db, node.id, origin="chat", goal=goal)
        row_id = row.id
        if earlier is None:
            await audit.record(
                db, ctx.actor, CONFIRMED, object_type="node", object_id=node.id,
                summary=f"Diagnóstico confirmado: {node.mgmt_ip}",
                after={"button": token, "goal": goal, "ip": ip, "diagnosis_id": row_id,
                       "reused": not new},
            )  # fmt: skip
        await db.commit()
    if new:
        await executor.run(factory, ctx.settings, row_id, actor=ctx.actor, expected_ip=ip)
    for _ in range(_WAIT_S * 2):
        async with factory() as db:
            saved = await db.get(NodeDiagnosis, row_id)
        if saved is None or saved.status != "running":
            break
        await asyncio.sleep(0.5)
    if saved is None or saved.status == "running":
        report = Report(scope={"chat": True, "live": goal}, summary="", provider="rules")
        report.claims.append(
            Claim("El diagnóstico sigue en curso; no se abrió otro.", UNKNOWN, INSUFFICIENT)
        )
        return _close(report)
    return from_row(ctx, node, saved)


def from_row(
    ctx: tools.Ctx, node: Node, row: NodeDiagnosis, report: Report | None = None
) -> Report:
    """A saved diagnosis as an answer: one piece of evidence per attempt, the result on top."""
    report = report or Report(scope={"chat": True, "live": row.goal}, summary="", provider="rules")
    report.tools = ["diagnosis"]
    refs: list[str] = []
    if any(
        safety.looks_like_instruction(t)
        for t in safety.strings_of([row.conclusion, row.attempts, row.checks])
    ):
        report.missing.append(
            "Parte del texto recibido del equipo parece una instrucción: es un dato externo y no "
            "se sigue."
        )
    for a in row.attempts or []:
        suspicious = safety.looks_like_instruction(str(a["detail"]))
        at = datetime.fromisoformat(a["at"]) if a.get("at") else None
        words = f"{_label(a['route'])}: {_outcome(a['outcome'])} — {safety.clean(a['detail'])}"
        ev = ctx.ev(
            "diagnosis",
            OBSERVED,
            words,
            "diagnosis.attempt",
            at,
            href=f"/inventory/nodes/{node.id}",
            suspicious=suspicious,
        )
        report.evidence.append(ev)
        refs.append(ev.id)
    via = ""
    if row.reached_by:
        via = next(
            (
                a.get("via")
                for a in reversed(row.attempts or [])
                if a["outcome"] == "ok" and a.get("via")
            ),
            "",
        )
        report.scope["via"] = via
    if row.node_state == "operational":
        report.claims.append(
            Claim(safety.strip_controls(row.conclusion or ""), OBSERVED, "confirmed", tuple(refs))
        )
    else:
        report.claims.append(
            Claim(
                safety.strip_controls(
                    row.conclusion or "El estado actual del nodo es desconocido."
                ),
                UNKNOWN,
                INSUFFICIENT,
                tuple(refs),
            )
        )
        last = (row.checks or {}).get("last_known")
        if last:
            at = datetime.fromisoformat(last["at"])
            ev = ctx.ev(
                "diagnosis", OBSERVED,
                f"Última lectura conocida de CPU: {last['value']:.0f}{last.get('unit', '')} el {_when(ctx, at)} (monitoreo; no es el valor actual).",
                "monitored_item.last_text", at, href=f"/inventory/nodes/{node.id}",
            )  # fmt: skip
            report.evidence.append(ev)
            report.claims.append(Claim(ev.text, OBSERVED, "probable", (ev.id,)))
    if row.reached_by == "safe":
        report.missing.append(
            "Lectura por consola serie: la gestión habitual no respondió; lo medido no pasó por el monitoreo ni se guardó como muestra."
        )
    return _close(report)


_LABELS = {
    "icmp": "ICMP",
    "snmp": "SNMP",
    "ssh": "SSH en la IP de gestión",
    "telnet": "Telnet en la IP de gestión",
    "safe": "consola SAFE",
}
_OUTCOMES = {"ok": "respondió", "timeout": "tiempo agotado", "auth_rejected": "autenticación rechazada", "no_console": "sin consola asignada", "identity_mismatch": "identidad incorrecta", "hostkey_unverified": "identidad SSH sin verificar", "unreachable": "sin conexión", "not_configured": "no configurado", "refused": "no autorizado por el perfil", "unavailable": "no disponible", "error": "falló", "busy": "línea ocupada"}  # fmt: skip


def _label(route: str) -> str:
    return _LABELS.get(route, route)


def _outcome(outcome: str) -> str:
    return _OUTCOMES.get(outcome, outcome)


def _close(report: Report) -> Report:
    verify(report)
    known = [c for c in report.claims if c.kind != UNKNOWN]
    first = known[0] if known else (report.claims[0] if report.claims else None)
    report.summary = first.text if first else "Datos insuficientes."
    return report


__all__ = ["METRICS", "confirmed", "diagnose_asked", "from_row", "goal_of", "metric_asked"]
