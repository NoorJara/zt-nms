# ruff: noqa: E501
"""Which device a question is about, and what was already tried by console (ADR-104).

Nothing here talks to a device. A session is opened only when the WHOLE question is a recognized
order («Diagnostica X ahora») or current-value request («CPU actual de X») whose target resolves to
exactly one device: the one selected in the chat. Anything else runs nothing. «¿Se intentó por
consola?» is answered only from the diagnosis stored for that episode.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select

from ztnms.core.alert_query import plain
from ztnms.core.models import Alert, Node, NodeDiagnosis
from ztnms.modules.ai import live, safety, tools
from ztnms.modules.ai.model import INSUFFICIENT, OBSERVED, UNKNOWN, Claim, Report

NO_ATTEMPT = "No consta un intento de consola SAFE en este episodio"
# outcomes that mean the executor did not try to reach the line
_NOT_TRIED = {"no_console", "not_configured", "refused", "unavailable", "busy"}

# the whole question must match: «¿cómo fue el diagnóstico?» is not an order
_NOW = r"(?: (?:ahora(?: mismo)?|ya))?"
_DIAGNOSE = re.compile(
    r"(?:diagnostica|diagnosticar|diagnosticame|diagnostique|"
    r"(?:haz|hazme|ejecuta|corre|lanza|realiza) (?:un |el )?diagnostico(?: (?:de|del|a|al|en))?)"
    rf"{_NOW}(?: (?P<slot>.+?))??{_NOW}"
)
_CPU = re.compile(
    r"(?:(?:cual es|cuanta es|dame|muestrame|muestra|dime|ver) )?(?:(?:el|la) )?"
    r"(?:(?:uso|valor|porcentaje) de )?(?:(?:la|el) )?(?:cpu|procesador)(?: (?:actual|ahora))?"
    rf"(?: (?:de|del|en)(?: (?P<slot>.+?))??)?(?: actual)?{_NOW}"
)
_CPU_HOW_MUCH = re.compile(
    rf"cuant[ao] (?:de )?(?:cpu|procesador) (?:usa|tiene|consume){_NOW}(?: (?P<slot>.+?))??{_NOW}"
)
_NOUN = re.compile(
    r"\b(?:el|un|del|al|ese|este|ultimo|hay|hubo) diagnostico\b|\bresultados? (?:del? )?"
)
_PAST_SLOT = re.compile(r"\b(ayer|anoche|antes|semana|mes|hoy|ultim[oa]s?|fue|hubo|tuvo|estuvo)\b")
_GENERIC = frozenset(
    ["", "este", "este equipo", "este nodo", "ese equipo", "ese nodo", "el equipo", "el nodo",
     "equipo", "nodo", "del equipo", "el equipo seleccionado", "este equipo seleccionado"]
)  # fmt: skip

_HISTORY = re.compile(
    r"\b(intento|intentaron|intentado|probo|probaron|probado|se uso|usaron|usado|abrio|abrieron|"
    r"abierto|entro|entraron|accedio|accedieron|llego|hubo|hizo|hicieron|hecho|fue|dio|salio|"
    r"ejecuto|ejecutaron|ejecutado|conecto|conectaron|consta|diagnosticado|diagnosticaron|"
    r"se diagnostico|ya se|registro|registraron|registrado|mostro|mostraron|encontro|encontraron|"
    r"concluyo|arrojo|arrojaron|vio|vieron|dijo|indico|reporto|informo|quedo|obtuvo|detecto|"
    r"devolvio|guardo|guardado)\b"
)
_ABOUT = re.compile(r"\b(consola|diagnostic\w*)\b")
_ALARM_REF = r"(?:#\s*|\b(?:alarma|alerta) (?:numero )?#?\s*)(\d+)"
# history only reads, so it can afford to be strict: any other word may be a device
_HISTORY_WORDS = frozenset("""a al algun alguna antes aqui automatico como con consola consta cual cuando de del
    diagnostico diagnosticado diagnosticaron diagnosticar dio el en entro entraron episodio equipo es ese esta
    este fue ha han hay hecho hizo hicieron hubo intentado intentaron intento la las le linea lo los no nodo o
    para por probado probaron probo que resultado safe salio se serie si su sobre un una ultima ultimo uso usado
    usaron valor ver vez y ya abrio abrieron abierto accedio accedieron llego ejecutado ejecuto ejecutaron
    conecto conectaron alarma alerta registro registraron registrado mostro mostraron encontro encontraron
    concluyo arrojo arrojaron vio vieron dijo indico reporto informo quedo obtuvo detecto devolvio guardo
    guardado resultados tiene tienen dieron cuales ni guardados""".split())  # fmt: skip  # noqa: SIM905


def _plain(question: str) -> str:
    text = re.sub(r"[¿?¡!,;]", " ", plain(question))
    text = " ".join(text.split()).strip(" .")
    return re.sub(r"^por favor | por favor$", "", text).strip(" .")


def parse_request(question: str) -> tuple[str, str] | None:
    """(goal, target words) when the question asks to connect now, else None."""
    if live.goal_of(question) is None:  # alarms, interfaces, routes: another question
        return None
    text = _plain(question)
    for goal, pattern in (("full", _DIAGNOSE), ("cpu", _CPU), ("cpu", _CPU_HOW_MUCH)):
        found = pattern.fullmatch(text)
        if found:
            slot = (found["slot"] or "").strip(" .")
            return None if _PAST_SLOT.search(slot) else (goal, slot)
    return None


def generic(slot: str) -> bool:
    return slot in _GENERIC


def _aliases(node: Node) -> Iterable[str]:
    for value in (node.shown_name, node.display_name, node.sys_name, str(node.mgmt_ip)):
        if value:
            yield plain(value)


def candidates(slot: str, nodes: list[Node]) -> list[Node]:
    """Every device the target words may mean, by any of its names, however short."""
    forms = {slot, re.sub(r"^(?:(?:el|la) )?(?:equipo|nodo|router|switch) ", "", slot)}
    return [n for n in nodes if forms & set(_aliases(n))]


def written(question: str, nodes: list[Node]) -> list[Node]:
    """Devices any of whose names, however short, is a whole word of the request.

    A device may be called «AHORA» or «A»: then the same words mean two things, so it is offered
    as one more candidate."""
    text = _plain(question)
    return [
        n
        for n in nodes
        if any(re.search(rf"(?<![\w.-]){re.escape(a)}(?![\w-])", text) for a in _aliases(n))
    ]


def shared_name(question: str, nodes: list[Node]) -> bool:
    """Two of these devices answer to the same written name: which one is meant is unknown."""
    text = _plain(question)
    seen: set[str] = set()
    for node in nodes:
        names = {
            a for a in _aliases(node) if re.search(rf"(?<![\w.-]){re.escape(a)}(?![\w-])", text)
        }
        if names & seen:
            return True
        seen |= names
    return False


def mentioned(question: str, selected: Node | None, nodes: list[Node]) -> list[Node]:
    """Other devices written somewhere in the question (names of three characters or more)."""
    text = plain(question)
    return [
        n
        for n in nodes
        if (selected is None or n.id != selected.id)
        and any(
            len(a) > 2 and re.search(rf"(?<![\w-]){re.escape(a)}(?![\w-])", text)
            for a in _aliases(n)
        )
    ]


def history_asked(question: str) -> bool:
    """A question about what was done («¿Ya se hizo el diagnóstico?»): never an order to connect."""
    text = _plain(question)
    return (
        parse_request(question) is None
        and bool(_ABOUT.search(text))
        and bool(_HISTORY.search(text) or _NOUN.search(text))
    )


def history_words(question: str, nodes: list[Node]) -> tuple[list[int], list[Node], list[str]]:
    """(alarm numbers, devices, unexplained words) written in a history question."""
    text = _plain(question)
    refs = sorted({int(n) for n in re.findall(_ALARM_REF, text)})
    rest = re.sub(_ALARM_REF, " ", text)
    named = mentioned(rest, None, nodes)
    # a name of one or two letters counts only right after «en»/«de», where a target goes
    targets = re.findall(
        r"\b(?:en|de|del|sobre|para|por|a|con|o|y) (?:el |la )?(?:equipo |nodo )?(?=([\w.-]+))",
        rest,
    )
    targets += rest.split()[-1:]  # «…por consola, A?»
    for word in targets:
        named += [n for n in candidates(word.strip(".-"), nodes) if n not in named]
    for alias in sorted({a for n in named for a in _aliases(n)}, key=len, reverse=True):
        rest = re.sub(rf"(?<![\w-]){re.escape(alias)}(?![\w-])", " ", rest)
    words = [w.strip(".-_:") for w in re.findall(r"[\w.:#-]+", rest)]
    return refs, named, [w for w in words if w and w not in _HISTORY_WORDS][:5]


_COORDINATOR = re.compile(r"\b(?:o|u|y|e|ni)\b")
# «ese episodio», «esta alarma», «aquí»: what is selected on screen
_THIS_EPISODE = re.compile(
    r"\b(?:(?:ese|este|el mismo) (?:episodio|caso)|(?:esa|esta|la misma) (?:alarma|alerta|falla)"
    r"(?! *(?:numero )?#? *\d)|aqui)\b"
)
_THIS_DEVICE = re.compile(r"\b(?:ese|este|el mismo) (?:equipo|nodo|router|switch)\b")


_SHORT_INTRO = (
    "(?:"
    + "|".join(
        rf"(?<=\b{word} )"
        for word in (
            "en",
            "de",
            "del",
            "por",
            "para",
            "a",
            "o",
            "y",
            "con",
            "sobre",
            "equipo",
            "nodo",
        )
    )
    + ")"
)


@dataclass
class Part:
    """What one coordinated part of a history question refers to; all of it must be one device."""

    alarms: list[int] = field(default_factory=list)
    devices: list[int] = field(default_factory=list)
    this_episode: bool = False
    this_device: bool = False


def history_parts(question: str, named: list[Node]) -> list[Part]:
    """Split «en la alarma #4 de B o en A» into the references that go together."""
    text = _THIS_DEVICE.sub(" ¶ ", _THIS_EPISODE.sub(" § ", _plain(question)))
    text = re.sub(_ALARM_REF, r" ¤\1 ", text)
    aliases = sorted(((a, n.id) for n in named for a in _aliases(n)), key=lambda x: -len(x[0]))
    for alias, node_id in aliases:
        name = rf"(?<![\w.¤¦-]){re.escape(alias)}(?![\w-])"
        if len(alias) <= 2:  # a name only where a target goes, or at the end
            name = rf"{_SHORT_INTRO}{name}|{name}(?= *$)"
        text = re.sub(name, f" ¦{node_id} ", text)
    parts = []
    for chunk in _COORDINATOR.split(text):
        part = Part(
            [int(n) for n in re.findall(r"¤(\d+)", chunk)],
            list(dict.fromkeys(int(n) for n in re.findall(r"¦(\d+)", chunk))),
            "§" in chunk,
            "¶" in chunk,
        )
        if part.alarms or part.devices or part.this_episode or part.this_device:
            parts.append(part)
    return parts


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


async def history(
    ctx: tools.Ctx, node: Node | None, alert: Alert | None, question: str = "consola"
) -> Report:
    """What the stored diagnosis of the episode says. Reads only.

    About the console, the SAFE line alone; about «the diagnosis», every recorded attempt."""
    console_only = "consola" in _plain(question)
    report = Report(scope={"chat": True}, summary="", provider="rules")
    report.tools = ["diagnosis"]
    if not ctx.can("core.inventory.view"):
        report.denied.append("Su rol no permite consultar los diagnósticos de equipos.")
        report.summary = report.denied[0]
        report.claims.append(Claim(report.summary, UNKNOWN, INSUFFICIENT))
        return report
    unread = alert is None and bool(tools.denial(ctx, "alerts"))
    if alert is None and node is not None and not unread:
        alert = await _episode(ctx, node)
    row = None
    if alert is not None:
        row = (
            await ctx.db.execute(select(NodeDiagnosis).where(NodeDiagnosis.alert_id == alert.id))
        ).scalar_one_or_none()
        if node is None and alert.node_id:
            node = await ctx.db.get(Node, alert.node_id)
            if node is not None and node.origin == "internal":
                node = None
        state = "resuelta" if alert.state == "resolved" else "abierta"
        episode = f"Episodio consultado: alarma #{alert.id} ({state}), abierta el {alert.opened_at:%Y-%m-%d %H:%M} UTC."
        report.scope.update(alert_id=alert.id, link=f"/m/alerting/alert/{alert.id}")
        report.scope["filter_text"] = episode
    else:
        report.scope["filter_text"] = (
            "No hay un episodio de equipo sin respuesta guardado para este contexto."
        )
    recorded = list(row.attempts or []) if row else []
    attempts = [a for a in recorded if a.get("route") == "safe" or not console_only]
    tried = [a for a in attempts if a.get("outcome") not in _NOT_TRIED]
    refs: list[str] = []
    said: list[str] = []
    for a in tried or attempts:
        at = datetime.fromisoformat(a["at"]) if a.get("at") else None
        detail, via = str(a.get("detail") or ""), str(a.get("via") or "")
        suspicious = safety.looks_like_instruction(f"{detail} {via}")
        if suspicious:  # data from the device or the console server: never repeated as a finding
            detail, via = "texto recibido omitido porque parece una instrucción", ""
        words = (
            ("" if console_only else f"{live._label(a['route'])}: ")
            + f"{live._outcome(a['outcome'])} — {safety.clean(detail)}"
            + (f" · {safety.clean(via)}" if via else "")
            + (f" · {at:%Y-%m-%d %H:%M:%S} UTC" if at else "")
        )
        said.append(words)
        ev = ctx.ev(
            "diagnosis", OBSERVED,
            f"consola SAFE: {words}" if console_only else words, "diagnosis.attempt", at,
            href=f"/inventory/nodes/{node.id}" if node else None,
            suspicious=suspicious,
        )  # fmt: skip
        report.evidence.append(ev)
        refs.append(ev.id)
    words = "; ".join(said)
    if tried:
        head = (
            "Sí consta un intento de consola SAFE en este episodio"
            if console_only
            else "Diagnóstico guardado de este episodio"
        )
        report.summary = f"{head}: {words}."
        report.claims.append(Claim(report.summary, OBSERVED, "confirmed", tuple(refs)))
    else:
        report.summary = (
            f"{NO_ATTEMPT}." if console_only else "No consta un diagnóstico en este episodio."
        )
        report.claims.append(Claim(report.summary, UNKNOWN, INSUFFICIENT, tuple(refs)))
        why = ""
        if attempts:
            why = f"El registro indica que no se llegó a intentar la línea: {words}."
        elif row is not None and row.status in ("pending", "running"):
            why = "El diagnóstico de este episodio todavía no ha terminado."
        elif row is not None and row.reached_by:
            why = f"El diagnóstico guardado muestra que el equipo respondió por {live._label(row.reached_by)}."
        if unread:
            why = "Su rol o la instalación no permiten consultar alertas: no se pudo buscar el episodio."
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
                f"Hay además diagnósticos pedidos a mano para {safety.clean(tools.node_name(node))} (el último, "
                f"{manual.created_at:%Y-%m-%d %H:%M} UTC), que no pertenecen a un episodio: "
                "véalos en la ficha del equipo."
            )
    report.missing.append("Esta consulta solo leyó registros guardados: no abrió ninguna sesión.")
    report.confidence = "confirmed" if tried else INSUFFICIENT
    return report


async def history_of_each(
    ctx: tools.Ctx, targets: list[tuple[Node | None, Alert | None]], question: str
) -> Report:
    """The stored result of every device or alarm asked about, each with its episode."""
    merged = Report(scope={"chat": True}, summary="", provider="rules")
    merged.tools = ["diagnosis"]
    lines: list[str] = []
    confirmed = True
    for node, alert in targets:
        part = await history(ctx, node, alert, question)
        name = (
            safety.clean(tools.node_name(node)) if node else f"Alerta #{alert.id if alert else ''}"
        )
        line = f"{name}: {part.summary} {part.scope.get('filter_text') or ''}".strip()
        lines.append(line)
        refs = tuple(e.id for e in part.evidence)
        merged.evidence += part.evidence
        confirmed = confirmed and part.confidence == "confirmed"
        merged.claims.append(
            Claim(line, OBSERVED, "confirmed", refs)
            if part.confidence == "confirmed"
            else Claim(line, UNKNOWN, INSUFFICIENT, refs)
        )
        merged.missing += [m for m in part.missing if m not in merged.missing]
    if any(a is not None for _, a in targets):
        merged.missing += [
            f"Para {safety.clean(tools.node_name(n))} no indicó una alarma: se muestra su último "
            "episodio de equipo sin respuesta, si existe."
            for n, a in targets
            if a is None and n is not None
        ]
    merged.summary = "\n".join(lines)
    merged.confidence = "confirmed" if confirmed else INSUFFICIENT
    return merged


__all__ = [
    "NO_ATTEMPT",
    "candidates",
    "generic",
    "history",
    "history_asked",
    "history_of_each",
    "history_parts",
    "history_words",
    "mentioned",
    "parse_request",
    "shared_name",
    "written",
]
