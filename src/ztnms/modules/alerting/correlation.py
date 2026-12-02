# ruff: noqa: E501
"""Where on the access transport could a silent node's problem be (ADR-097). Pure: no database, no
network. ``correlation_gather`` brings the facts; this judges them.

The map (external graph) only says what DEPENDS on what. A segment is called probable only when the
map and an OBSERVATION agree: everything zt-nms monitors behind the segment is silent and the
neighbour before it recorded its port towards it down inside the window. Anything less keeps the
cause open and names the datum that is missing.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

SILENT, RESPONDING, UNKNOWN = "silent", "responding", "unknown"


@dataclass(frozen=True, slots=True)
class Edge:
    a: str
    b: str
    a_ports: tuple[str, ...] = ()
    b_ports: tuple[str, ...] = ()

    def ports_of(self, host: str) -> tuple[str, ...]:
        return self.a_ports if host == self.a else self.b_ports


@dataclass(frozen=True, slots=True)
class Observation:
    """Something observed, always with its time and where it comes from."""

    at: datetime | None
    source: str
    text: str


@dataclass(frozen=True, slots=True)
class HostFact:
    state: str = UNKNOWN  # SILENT | RESPONDING | UNKNOWN
    node_id: int | None = None  # None: not monitored by zt-nms
    seen: Observation | None = None


@dataclass(frozen=True, slots=True)
class PortFact:
    down: tuple[Observation, ...] = ()
    up: tuple[Observation, ...] = ()


@dataclass(frozen=True, slots=True)
class Segment:
    """A link without which ``members`` lose every path to an aggregator."""

    near: str  # the side towards the aggregator: the «previous neighbour»
    far: str
    near_ports: tuple[str, ...]
    far_ports: tuple[str, ...]
    members: tuple[str, ...]

    @property
    def words(self) -> str:
        port = f" ({', '.join(self.near_ports)})" if self.near_ports else ""
        other = f" ({', '.join(self.far_ports)})" if self.far_ports else ""
        return f"{self.near}{port} ↔ {self.far}{other}"


def _neighbours(edges: list[Edge], without: Edge | None = None) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for e in edges:
        out.setdefault(e.a, set())
        out.setdefault(e.b, set())
        if without is not None and {e.a, e.b} == {without.a, without.b}:
            continue
        out[e.a].add(e.b)
        out[e.b].add(e.a)
    return out


def _depth(near: dict[str, set[str]], roots: set[str]) -> dict[str, int]:
    depth = {r: 0 for r in roots if r in near}
    queue = deque(depth)
    while queue:
        here = queue.popleft()
        for there in near[here]:
            if there not in depth:
                depth[there] = depth[here] + 1
                queue.append(there)
    return depth


def segments_of(target: str, edges: list[Edge], aggregators: set[str]) -> list[Segment]:
    """The links the target cannot do without, nearest to the aggregator first. A redundant link is
    not one of them. Two parallel links between the same pair count as one adjacency."""
    full = _depth(_neighbours(edges), aggregators)
    if target not in full:
        return []
    out: list[Segment] = []
    seen: set[frozenset[str]] = set()
    for edge in edges:
        pair = frozenset((edge.a, edge.b))
        if pair in seen:
            continue
        seen.add(pair)
        cut = _depth(_neighbours(edges, edge), aggregators)
        if target in cut:
            continue
        lost = tuple(sorted(h for h in full if h not in cut))
        near, far = (edge.a, edge.b) if edge.a in cut else (edge.b, edge.a)
        parallel = [e for e in edges if frozenset((e.a, e.b)) == pair]
        near_ports = tuple(dict.fromkeys(p for e in parallel for p in e.ports_of(near)))
        far_ports = tuple(dict.fromkeys(p for e in parallel for p in e.ports_of(far)))
        out.append(Segment(near, far, near_ports, far_ports, lost))
    out.sort(key=lambda s: (-len(s.members), s.far))
    return out


@dataclass(slots=True)
class Judgement:
    verdict: str  # probable_segment | shared_dependency | uncertain | redundant | not_in_map
    segment: Segment | None = None
    access: Segment | None = None  # the target's last link towards the aggregator
    headline: str = ""
    cause: str = ""
    pro: list[Observation] = field(default_factory=list)
    con: list[Observation] = field(default_factory=list)
    checks_first: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def _of(members: tuple[str, ...], hosts: dict[str, HostFact], state: str) -> list[str]:
    return [m for m in members if hosts.get(m, HostFact()).state == state]


def judge(
    target: str,
    edges: list[Edge],
    aggregators: set[str],
    hosts: dict[str, HostFact],
    ports: dict[tuple[str, str], PortFact],
    alive: dict[str, Observation] | None = None,
) -> Judgement:
    """``ports[(near, far)]`` is what was observed on ``near``'s port(s) towards ``far``; ``alive``
    the silent hosts that answered by their console (powered, though without management)."""
    alive = alive or {}
    known = {h for e in edges for h in (e.a, e.b)}
    if target not in known or not aggregators & known:
        out = Judgement("not_in_map")
        out.headline = (
            "No se puede ubicar el tramo: el mapa no da un camino del nodo a un agregador."
        )
        out.cause = "Causa no determinada."
        out.missing.append(
            f"Los enlaces físicos entre {target} y un equipo agregador en la fuente de topología."
        )
        return out
    path = segments_of(target, edges, aggregators)
    if not path:
        out = Judgement("redundant")
        out.headline = "El mapa registra caminos alternativos: ningún tramo único explica la pérdida de gestión."
        out.cause = "Causa no determinada; un solo corte de enlace no la explicaría según el mapa."
        out.missing.append(
            f"El estado de todos los puertos de acceso de {target} dentro de la ventana."
        )
        return out
    access = path[-1]
    silent_of = {s: _of(s.members, hosts, SILENT) for s in path}
    answering = {s: _of(s.members, hosts, RESPONDING) for s in path}
    # nearest to the aggregator first: the widest segment that is silent as a whole AND observed down
    chosen = next(
        (
            s
            for s in path
            if not answering[s]
            and target in s.members
            and ports.get((s.near, s.far), PortFact()).down
            and hosts.get(s.near, HostFact()).state != SILENT
        ),
        None,
    )
    shared = next((s for s in path if not answering[s] and len(silent_of[s]) >= 2), None)
    focus = chosen or shared or access
    out = Judgement("uncertain", segment=None, access=access)
    seen_port = ports.get((focus.near, focus.far), PortFact())
    out.pro += list(seen_port.down)
    out.con += list(seen_port.up)
    for name in silent_of[focus]:
        if (obs := hosts[name].seen) is not None:
            out.pro.append(obs)
    out.pro += [alive[m] for m in focus.members if m in alive]
    near_fact = hosts.get(focus.near, HostFact())
    if chosen is not None or shared is not None:
        # the neighbour before the segment answering is what a failure beyond it looks like
        if near_fact.state == RESPONDING and near_fact.seen is not None:
            out.pro.append(near_fact.seen)
        witnesses: dict[str, None] = {}
    else:
        # who still answers beside the target: whatever they share with it is working
        witnesses = dict.fromkeys(n for s in reversed(path) for n in answering[s])
        for name in (*witnesses, focus.near):
            fact = hosts.get(name, HostFact())
            if fact.state == RESPONDING and fact.seen is not None and fact.seen not in out.con:
                out.con.append(fact.seen)
    unmonitored = [m for m in focus.members if hosts.get(m, HostFact()).node_id is None]
    port_words = ", ".join(focus.near_ports) or "(puerto no registrado en el mapa)"
    if chosen is not None:
        out.verdict, out.segment = "probable_segment", chosen
        out.headline = f"Tramo probable: {chosen.words}."
        powered = chosen.far in alive
        what = (
            "el medio físico y los puertos de los extremos"
            if powered
            else "medio físico, puerto o equipo extremo"
        )
        out.cause = (
            f"Interrupción del tramo {chosen.words}: {len(silent_of[chosen])} equipo(s) que dependen de él "
            f"no responden la gestión y {chosen.near} registró su puerto caído. La evidencia no distingue "
            f"entre {what}."
        )
        far_check = (
            f"El medio entre {chosen.near} y {chosen.far} (fibra o radio) y el puerto del extremo "
            f"({chosen.far} está encendido: respondió por consola)."
            if powered
            else f"El medio entre {chosen.near} y {chosen.far} (fibra o radio) y la alimentación de {chosen.far}."
        )
        out.checks_first = [
            f"En {chosen.near}: estado, errores y potencia óptica/radio del puerto {port_words}.",
            far_check,
        ]
    elif shared is not None:
        out.verdict, out.segment = "shared_dependency", shared
        out.headline = f"Dependencia compartida, sin falla observada en el tramo {shared.words}."
        out.cause = (
            f"Causa no determinada. El mapa registra que {len(silent_of[shared])} equipos sin gestión "
            f"dependen de {shared.words}, pero no hay una caída observada en ese tramo."
        )
        out.checks_first = [f"El estado actual del puerto {port_words} de {shared.near}."]
    else:
        out.headline = "Causa no determinada: no hay evidencia que señale un tramo de transporte."
        others = (
            f" Otros equipos que comparten el camino responden ({', '.join(witnesses)})."
            if witnesses
            else ""
        )
        out.cause = (
            f"Causa no determinada.{others} Siguen siendo posibles el propio equipo, su alimentación o su "
            f"último enlace {access.words}."
        )
        out.checks_first = [
            f"En {access.near}: estado del puerto {', '.join(access.near_ports) or '(no registrado)'} hacia {access.far}.",
            f"Alimentación y estado físico de {target} en el sitio.",
        ]
    if not seen_port.down and not seen_port.up:
        out.missing.append(
            f"El estado, dentro de la ventana, del puerto {port_words} de {focus.near} hacia {focus.far}."
        )
    if near_fact.state == UNKNOWN:
        out.missing.append(f"Si {focus.near} (vecino anterior) responde en la ventana.")
    if unmonitored:
        out.missing.append(
            f"El estado de {', '.join(unmonitored)}: está(n) en el mapa pero zt-nms no lo(s) monitorea."
        )
    unread = [
        m
        for m in focus.members
        if (f := hosts.get(m)) and f.node_id is not None and f.state == UNKNOWN
    ]
    if unread:
        out.missing.append(
            f"Si {', '.join(unread)} responde(n) o no en la ventana: no hay una observación reciente."
        )
    if out.verdict != "probable_segment":
        out.missing.append(
            f"La causa en {target}: estado de alimentación o registro local del equipo del momento de la pérdida."
        )
    return out


__all__ = [
    "RESPONDING", "SILENT", "UNKNOWN", "Edge", "HostFact", "Judgement", "Observation", "PortFact",
    "Segment", "judge", "segments_of",
]  # fmt: skip
