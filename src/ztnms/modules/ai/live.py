"""«CPU del nodo X»: one value asked for by name, from the usual path or, when that does not
answer, through the node's SAFE console line (ADR-094).

The usual path is what zt-nms already stored from the monitoring (SNMP); this module never polls
it. Only when the node's management is judged unreachable (not «up» or silent for longer than the
check allows) and the node has a console line, ONE read-only command of the profile's ``live``
key is sent through that line, after the line proved to be that node. The answer always says
the value, the time and the way it was obtained, and what it could not establish.
"""

from __future__ import annotations

import re
from datetime import datetime

from sqlalchemy import select

from ztnms.core.cli_spec import CliRefusedError
from ztnms.core.models import CatalogItem, MonitoredItem, Node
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

# closed list: a question word -> the profile's metric word -> the catalog metric of the monitoring
METRICS = {"cpu": ("CPU", "cpu.usage")}
_ASKED = {"cpu": re.compile(r"\b(cpu|procesador)\b", re.I)}
_OTHER = re.compile(r"\b(alarmas?|alertas?|fallas?|interfaz|interface|ospf|traps?)\b", re.I)


def metric_asked(question: str) -> str | None:
    """The metric a question asks for, only when it is a plain «how much is X on that node»."""
    for metric, pattern in _ASKED.items():
        if pattern.search(question) and not _OTHER.search(question):
            return metric
    return None


def management_ok(ctx: tools.Ctx, node: Node) -> bool:
    """Whether the usual path answered recently: «up»/«warning» and a state check inside the
    window the evaluator itself uses for silence."""
    every = int(ctx.settings.status_check_s) if ctx.settings is not None else 300
    if node.mon_status not in ("up", "warning") or node.mon_last_ok_at is None:
        return False
    return (ctx.now - node.mon_last_ok_at).total_seconds() <= max(900, 3 * every)


async def stored(ctx: tools.Ctx, node: Node, catalog_metric: str) -> MonitoredItem | None:
    row = (
        await ctx.db.execute(
            select(MonitoredItem)
            .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
            .where(
                CatalogItem.node_id == node.id,
                CatalogItem.metric_key == catalog_metric,
                MonitoredItem.origin != "internal",
                MonitoredItem.last_value.is_not(None),
            )
            .order_by(MonitoredItem.last_at.desc().nulls_last())
            .limit(1)
        )
    ).scalar_one_or_none()
    return row


def _num(value: float, unit: str) -> str:
    text = f"{value:.0f}" if float(value).is_integer() else f"{value:.1f}"
    return f"{text}{unit}"


def _when(ctx: tools.Ctx, at: datetime | None) -> str:
    if at is None:
        return "sin hora registrada"
    age = tools.age_text(max(0, int((ctx.now - at).total_seconds())))
    return f"{at_words(at)} ({age})"


async def answer(ctx: tools.Ctx, node: Node, metric: str) -> Report:
    label, catalog_metric = METRICS[metric]
    name = safety.clean(node.shown_name or str(node.mgmt_ip))
    report = Report(scope={"chat": True, "live": metric}, summary="", provider="rules")
    report.tools = ["availability"]
    saved = await stored(ctx, node, catalog_metric)

    def stored_text() -> str:
        assert saved is not None  # noqa: S101
        unit = "%" if metric == "cpu" else ""
        return f"{label} guardado de {name}: {_num(saved.last_value or 0, unit)}"

    if management_ok(ctx, node):
        if saved is None:
            report.claims.append(
                Claim(
                    f"El monitoreo de {name} responde, pero no hay un ítem de {label} activo con "
                    "valor guardado.",
                    UNKNOWN,
                    INSUFFICIENT,
                )
            )
            report.missing.append(
                "No se usó la consola SAFE: la gestión habitual del nodo responde. Active el ítem "
                "en «Qué monitorear» para ver el valor."
            )
        else:
            e = ctx.ev(
                "collection", OBSERVED,
                f"{stored_text()}, leído por monitoreo SNMP el {_when(ctx, saved.last_at)}.",
                "monitored_item.last_text", saved.last_at, href=f"/inventory/nodes/{node.id}",
            )  # fmt: skip
            report.evidence.append(e)
            report.claims.append(Claim(e.text, OBSERVED, "confirmed", (e.id,)))
            report.scope["via"] = "monitoreo SNMP"
        return _close(report)

    # The usual path does not answer.
    why = f"estado «{node.mon_status}»" + (
        f", última respuesta {_when(ctx, node.mon_last_ok_at)}" if node.mon_last_ok_at else ""
    )
    a = ctx.ev(
        "availability", OBSERVED,
        f"La gestión habitual de {name} no responde ({why}).",
        "node.mon_status", node.mon_status_at, href=f"/inventory/nodes/{node.id}",
    )  # fmt: skip
    report.evidence.append(a)

    def stale_note() -> None:
        if saved is not None:
            s = ctx.ev(
                "collection", OBSERVED,
                f"Último {stored_text()} el {_when(ctx, saved.last_at)}: es una lectura anterior, "
                "no el valor actual.",
                "monitored_item.last_text", saved.last_at, href=f"/inventory/nodes/{node.id}",
            )  # fmt: skip
            report.evidence.append(s)
            report.claims.append(Claim(s.text, OBSERVED, "probable", (s.id,)))

    if node.console_server_id is None or node.console_port is None:
        report.claims.append(
            Claim(
                f"No se pudo leer la {label} de {name}: su gestión habitual no responde y el nodo "
                "no tiene una línea de consola SAFE asignada.",
                UNKNOWN, INSUFFICIENT, (a.id,),
            )
        )  # fmt: skip
        stale_note()
        report.missing.append("Asigne servidor y puerto de consola en «CLI» del nodo.")
        return _close(report)
    denied = tools.denial(ctx, "console")
    if denied:
        report.denied.append(denied)
        report.claims.append(
            Claim(f"No se intentó la consola SAFE: {denied}", UNKNOWN, INSUFFICIENT)
        )
        stale_note()
        return _close(report)

    from ztnms.modules.cli import console
    from ztnms.modules.discovery.service import catalog

    profile = catalog().get(node.profile_id or "")
    if profile is None or profile.cli is None or ctx.settings is None:
        report.claims.append(
            Claim(
                f"No se intentó la consola SAFE de {name}: el nodo no tiene un perfil con lectura "
                f"de {label} (identifíquelo primero).",
                UNKNOWN, INSUFFICIENT, (a.id,),
            )
        )  # fmt: skip
        stale_note()
        return _close(report)
    try:
        read = await console.read_metric(
            ctx.db, ctx.settings, node, profile.cli, metric, actor=ctx.actor
        )
    except (console.ConsoleNotConfiguredError, CliRefusedError) as exc:
        report.claims.append(
            Claim(f"No se pudo usar la consola SAFE de {name}: {safety.clean(str(exc))}",
                  UNKNOWN, INSUFFICIENT, (a.id,))
        )  # fmt: skip
        stale_note()
        return _close(report)
    report.tools.append("console")
    report.scope["via"] = read.via
    if read.ok and read.value is not None:
        unit = read.unit
        c = ctx.ev(
            "console", OBSERVED,
            f"{label} de {name}: {_num(read.value, unit)} · leído el "
            f"{at_words(read.at) if read.at else ''} "
            f"por {read.via} con «{read.command}»; la línea respondió con el nombre del nodo antes "
            "de enviar el comando.",
            "console.read", read.at, age_s=0, href=f"/inventory/nodes/{node.id}",
        )  # fmt: skip
        report.evidence.append(c)
        report.claims.append(Claim(c.text, OBSERVED, "confirmed", (c.id,)))
        report.missing.append(
            "Lectura por consola serie: la gestión habitual no responde, así que este valor no "
            "pasó por el monitoreo y no se guardó como muestra."
        )
        return _close(report)
    report.claims.append(Claim(_failure_words(read, name, label), UNKNOWN, INSUFFICIENT, (a.id,)))
    stale_note()
    return _close(report)


def _failure_words(read, name: str, label: str) -> str:  # type: ignore[no-untyped-def]
    where = f"por {read.via}"
    if read.kind == "identity":
        seen = f" (mostró «{safety.clean(read.seen)}»)" if read.seen else ""
        return (
            f"No se muestra la {label} de {name}: la línea {where} no respondió como ese equipo"
            f"{seen}. No se envió ningún comando ni se leyó ningún valor."
        )
    if read.kind.startswith("hostkey_"):
        return (
            f"No se leyó la {label} de {name} {where}: la identidad SSH del servidor de consolas "
            "para esa línea no está verificada o cambió. No se enviaron credenciales; revísela en "
            "«CLI» del nodo."
        )
    return f"No se pudo leer la {label} de {name} {where}: {safety.clean(read.error)[:160]}."


def _close(report: Report) -> Report:
    verify(report)
    known = [c for c in report.claims if c.kind != UNKNOWN]
    first = known[0] if known else (report.claims[0] if report.claims else None)
    report.summary = first.text if first else "Datos insuficientes."
    return report


__all__ = ["METRICS", "answer", "management_ok", "metric_asked"]
