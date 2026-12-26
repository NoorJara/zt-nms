"""What zt-nms saved about asking one device: the last reading that got an answer and the last
attempt that did not, each with its protocol, time and result.

An alarm's «last update» is not one of them: the evaluator moves it every time it looks again at
what is already stored. Nothing here asks the device.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, text

from ztnms.core.models import Alert, CatalogItem, MonitoredItem, Node, NodeStage
from ztnms.i18n import translate_text
from ztnms.modules.ai import safety, tools
from ztnms.modules.alerting import evaluator

# ``node.mon_detail`` of a check that got no usable answer (``discovery.status.next_status``)
ACCESS_REFUSED = "acceso SNMP rechazado"
QUERY_FAILED = "consulta SNMP fallida"
SILENT = "SNMP sin respuesta"
CLI_STAGES = {"lldp"}
STAGES = {
    "identify": "identificación",
    "discover": "descubrimiento",
    "catalog": "catálogo",
    "descriptors": "descripciones",
    "lldp": "vecinos LLDP",
}


@dataclass(frozen=True, slots=True)
class Poll:
    at: datetime
    protocol: str
    how: str  # what was asked
    result: str


@dataclass(frozen=True, slots=True)
class Reach:
    ok: Poll | None  # the newest answered reading on record
    failed: Poll | None  # the newest attempt without an answer on record
    others: tuple[Poll, ...]  # older or other failures that add something
    unmonitored: bool
    trap_at: datetime | None  # last trap attributed to the node: not a poll
    stale_after_s: int


def is_node_alarm(alert: Alert) -> bool:
    return alert.source == "rule" and (
        alert.detail.get("metric") == "node.status"
        or (alert.dedup_key.startswith("node:") and alert.dedup_key.endswith(":status"))
    )


def _check(node: Node) -> Poll | None:
    """The state check or the poller, when its latest result was no answer."""
    detail = node.mon_detail or ""
    if node.mon_status == "unmonitored" or node.mon_status_at is None:
        return None
    if not node.mon_fail_count and detail not in (ACCESS_REFUSED, QUERY_FAILED):
        return None
    result = safety.clean(detail or "sin respuesta")[:160]
    if node.mon_fail_count:
        result += f"; fallos consecutivos contados: {node.mon_fail_count}"
    return Poll(node.mon_status_at, "SNMP", "consulta de estado (sysUpTime)", result)


def _newest(found: Sequence[Poll]) -> Poll | None:
    return max(found, key=lambda p: p.at) if found else None


async def of_node(ctx: tools.Ctx, node: Node, *, traps: bool) -> Reach:
    ok: list[Poll] = []
    failed: list[Poll] = []
    if node.mon_last_ok_at is not None:
        ok.append(Poll(node.mon_last_ok_at, "SNMP", "consulta de estado (sysUpTime)", "respondió"))
    check = _check(node)
    if check is not None:
        failed.append(check)
    items = (
        await ctx.db.execute(
            select(CatalogItem.metric_key, CatalogItem.attrs, MonitoredItem)
            .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
            .where(CatalogItem.node_id == node.id, MonitoredItem.origin != "internal")
        )
    ).all()
    for metric, attrs, mon in items:
        protocol = "CLI" if (attrs or {}).get("source") == "cli" else "SNMP"
        what = f"ítem {safety.clean(metric)}"
        if mon.last_at is not None:
            ok.append(Poll(mon.last_at, protocol, what, "entregó un valor"))
        if mon.last_error and mon.last_polled_at is not None:
            failed.append(
                Poll(mon.last_polled_at, protocol, what, safety.clean(mon.last_error)[:160])
            )
    stages = await ctx.db.scalars(select(NodeStage).where(NodeStage.node_id == node.id))
    for stage in stages:
        if stage.finished_at is None or stage.status not in ("ok", "failed"):
            continue
        protocol = "CLI" if stage.stage in CLI_STAGES else "SNMP"
        what = f"etapa de {STAGES.get(stage.stage, stage.stage)}"
        if stage.status == "ok" and stage.stage in ("identify", "discover", "lldp"):
            ok.append(Poll(stage.finished_at, protocol, what, "terminó con respuesta"))
        elif stage.status == "failed":
            reason = safety.clean(stage.reason or "sin motivo registrado")[:160]
            if stage.attempts:
                reason += f" ({stage.attempts} intentos)"
            failed.append(Poll(stage.finished_at, protocol, what, reason))
    last = _newest(failed)
    others = tuple(sorted((p for p in failed if p is not last), key=lambda p: p.at)[-2:])
    trap_at = None
    if traps:
        trap_at = await ctx.db.scalar(
            text("SELECT max(time) FROM alert_event WHERE node_id = :n AND kind = 'trap'"),
            {"n": node.id},
        )
    every = int(ctx.settings.status_check_s) if ctx.settings is not None else 300
    return Reach(
        _newest(ok), last, others, node.mon_status == "unmonitored", trap_at, max(900, 3 * every)
    )


def at_words(at: datetime) -> str:
    return f"{at:%Y-%m-%d %H:%M:%S} UTC"


def poll_words(ctx: tools.Ctx, poll: Poll) -> str:
    age = translate_text(tools.age_text(max(0, int((ctx.now - poll.at).total_seconds()))))
    how, result = translate_text(poll.how), translate_text(poll.result)
    return f"{at_words(poll.at)} ({age}) · {poll.protocol}, {how}: {result}."


def no_ok_words(found: Reach) -> str:
    return "No consta ninguna lectura exitosa registrada de este nodo."


def no_failure_words(found: Reach) -> str:
    if found.unmonitored:
        return (
            "No consta un resultado de sondeo verificable: el nodo figura sin monitorear (sin "
            "credencial SNMP aplicable)."
        )
    return "No consta un intento fallido verificable en lo guardado."


def now_words(ctx: tools.Ctx, found: Reach) -> str:
    """Whether the silence is still on record, never why."""
    failed, ok = found.failed, found.ok
    if ok is not None and (failed is None or ok.at > failed.at):
        return (
            f"El resultado más reciente que consta ({at_words(ok.at)}) sí obtuvo respuesta; la "
            "alarma sigue abierta. No es una consulta al equipo en este momento."
        )
    if failed is None:
        return (
            "No se puede saber: no consta un resultado de sondeo verificable. La actualización de "
            "la alarma no es una consulta al equipo."
        )
    if (ctx.now - failed.at).total_seconds() > found.stale_after_s:
        return (
            f"No se puede saber: el último intento registrado es del {at_words(failed.at)} y no "
            "consta ninguno posterior."
        )
    return (
        f"El último intento registrado ({at_words(failed.at)}) tampoco obtuvo una respuesta "
        "válida. Es lo que consta hasta esa hora, no una consulta al equipo en este momento."
    )


def condition_words(ctx: tools.Ctx, node: Node, alert: Alert, found: Reach) -> str:
    """An open «node without answer» alarm, judged as the evaluator does: only a state check that
    got an answer after it opened closes it."""
    if found.unmonitored:
        since = ""
        if node.mon_last_ok_at is not None:
            since = f" desde el {at_words(node.mon_last_ok_at)}, la última respuesta registrada"
        why = safety.clean(node.mon_detail or "sin motivo registrado")[:160]
        return (
            f"No se puede saber{since}: el nodo figura sin monitorear ({why}) y la alarma no se "
            "cerrará sola."
        )
    if evaluator.answered_since(node, alert.opened_at) and node.mon_last_ok_at is not None:
        return (
            f"La consulta de estado del {at_words(node.mon_last_ok_at)} obtuvo respuesta. El "
            "evaluador la confirmará y cerrará la alarma en su próxima revisión."
        )
    said = f"{now_words(ctx, found)} {limit_words(found)}"
    failed = _check(node)
    fresh = failed is not None and (ctx.now - failed.at).total_seconds() <= found.stale_after_s
    newer_ok = (
        failed is not None and found.ok is not None and found.ok.at > failed.at
    )  # another reading answered: say that instead of «still silent»
    if failed is None or not fresh or newer_ok:
        return said
    head = "Sigue sin una respuesta válida" if not node.mon_fail_count else "Sigue sin respuesta"
    return f"{head}: {at_words(failed.at)}. {said}"


def limit_words(found: Reach) -> str:
    if found.failed is not None and ACCESS_REFUSED in found.failed.result:
        return (
            "El rechazo del acceso SNMP indica que algo respondió, pero lo guardado no determina "
            "el motivo del rechazo ni el estado del equipo."
        )
    return (
        "La causa queda abierta: un sondeo sin respuesta no distingue entre el equipo, la red, un "
        "filtro, el puerto o la credencial, y no demuestra que el equipo esté apagado."
    )


__all__ = [
    "Poll",
    "Reach",
    "at_words",
    "condition_words",
    "is_node_alarm",
    "limit_words",
    "no_failure_words",
    "no_ok_words",
    "now_words",
    "of_node",
    "poll_words",
]
