# ruff: noqa: E501
"""Where on the access transport could a silent node's problem be (ADR-097). Pure: no database, no
network. ``correlation_gather`` brings the facts; this judges them.

The map (external graph) only says what DEPENDS on what. A segment is called probable only when the
map and the OBSERVATIONS agree, all of them current: every device behind it is known to be silent,
the neighbour before it is known to respond, and every one of its port(s) towards it was last seen
down inside the window. A recovered port, a parallel link not known to be down, a device nobody can
speak for, or a map cut short keep the cause open, and the report says which of those it was.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

SILENT, RESPONDING, UNKNOWN = "silent", "responding", "unknown"


@dataclass(frozen=True, slots=True)
class Edge:
    a: str
    b: str
    a_ports: tuple[str, ...] = ()
    b_ports: tuple[str, ...] = ()
    lines: int = 1  # physical lines this one relation of the map stands for

    def ports_of(self, host: str) -> tuple[str, ...]:
        return self.a_ports if host == self.a else self.b_ports


@dataclass(frozen=True, slots=True)
class Observation:
    """Something observed, always with its time and where it comes from."""

    at: datetime | None
    source: str
    text: str
    # records that describe ONE fall of one port (its samples, traps and the alarm made from them);
    # a recovery closes it, so a later fall is another one
    incident: str = ""
    port: str = ""  # the interface it was read on, kept even when its fall cannot be told


@dataclass(frozen=True, slots=True)
class HostFact:
    state: str = UNKNOWN  # SILENT | RESPONDING | UNKNOWN
    node_id: int | None = None  # None: not monitored by zt-nms
    seen: Observation | None = None


@dataclass(frozen=True, slots=True)
class PortFact:
    down: tuple[Observation, ...] = ()  # the current fall of ports whose LAST observation is down
    up: tuple[Observation, ...] = ()
    not_down: tuple[str, ...] = ()  # why a port towards the segment is not known to be down
    other: tuple[Observation, ...] = ()  # last observation is neither up nor down
    earlier: tuple[Observation, ...] = ()  # records that say nothing about the state now
    # (port in lower case, start, label, is the fall in force, recovery time) of every fall seen
    episodes: tuple[tuple[str, datetime, str, bool, datetime | None], ...] = ()
    unsure: tuple[str, ...] = ()  # ports (lower case) whose order of events cannot be told
    notes: tuple[str, ...] = ()  # doubts about the past that do not weigh on the state now


# at the same instant the reading that claims less wins
_RANK = {"down": 0, "up": 2}
# two sources this close do not tell which of two opposite readings happened first
SAME_MOMENT = timedelta(seconds=1)


def unique_ports(ports: tuple[str, ...]) -> tuple[str, ...]:
    """A port written twice (or with other capitals) is ONE port."""
    return tuple({p.lower(): p for p in reversed(ports)}.values())[::-1]


def _order_doubts(seen: list[tuple[str, Observation]]) -> list[tuple[Observation, Observation]]:
    """Every pair of «down» and «up» whose order cannot be told, whatever lies between them."""
    firm = [(s, o) for s, o in seen if s in ("down", "up") and o.at is not None]
    out = []
    for i, (a, x) in enumerate(firm):
        for b, y in firm[i + 1 :]:
            assert x.at is not None  # noqa: S101 - filtered above
            assert y.at is not None  # noqa: S101
            if y.at - x.at > SAME_MOMENT:
                break
            if a != b and (x.at == y.at or x.source != y.source):
                out.append((x, y))
    return out


def _clean_fall(
    start: datetime,
    end: datetime | None,
    seen: list[tuple[str, Observation]],
    doubts: list[tuple[Observation, Observation]],
) -> bool:
    """A fall is told apart only if neither its start nor its end lies in a doubt, and after any
    earlier doubt the port was seen up beyond question."""
    spans = [(x.at, y.at) for x, y in doubts if x.at is not None and y.at is not None]
    if any(a <= t <= b for a, b in spans for t in (start, end) if t is not None):
        return False
    before = [b for _a, b in spans if b < start]
    if not before:
        return True
    doubtful = {id(o) for pair in doubts for o in pair}
    return any(
        s == "up" and o.at is not None and max(before) < o.at <= start and id(o) not in doubtful
        for s, o in seen
    )


def port_fact(
    ports: tuple[str, ...],
    events: list[tuple[str, str, Observation]],
    disabled: frozenset[str] = frozenset(),
) -> PortFact:
    """``events`` = (port, state, observation); ``state`` is "down", "up" or any other reading the
    device gave (unknown, notPresent…). Each port counts as what was seen LAST: only a down says it
    is down now. Each fall is its own episode, closed by a recovery."""
    down: list[Observation] = []
    up: list[Observation] = []
    other: list[Observation] = []
    earlier: list[Observation] = []
    why: list[str] = []
    episodes: list[tuple[str, datetime, str, bool, datetime | None]] = []
    unsure: list[str] = []
    notes: list[str] = []
    for port in unique_ports(ports):
        timed = [
            (o.at, _RANK.get(state, 1), i, state, o)
            for i, (p, state, o) in enumerate(events)
            if p.lower() == port.lower() and o.at is not None
        ]
        if not timed:
            why.append(f"no hay estado del puerto {port} en la ventana")
            continue
        timed.sort(key=lambda t: t[:3])
        label, closed = "", True
        falls: list[list[Any]] = []  # [start, label, recovery time]
        seen: list[tuple[str, Observation]] = []
        for at, _rank, _i, state, obs in timed:
            if state == "down" and closed:
                label = f"{obs.incident or port} · caída de las {at:%H:%M:%S} UTC"
                again = sum(1 for f in falls if f[1].startswith(label))
                if again:  # another fall within the same second is still another one
                    label += f" ({again + 1}.ª de ese segundo, {at:%S.%f})"
                falls.append([at, label, None])
                closed = False
            seen.append((state, replace(obs, incident=label, port=port)))
            if state == "up":
                if not closed:
                    falls[-1][2] = at
                closed = True
        state, last = seen[-1]
        current = falls[-1][1] if falls else ""
        doubts = _order_doubts(seen)
        sure = [f for f in falls if _clean_fall(f[0], f[2], seen, doubts)]
        if len(sure) < len(falls):
            unsure.append(port.lower())
            told = {f[1] for f in sure}
            if current not in told:
                current = ""  # where the fall in force began is unknown; its state is not
            seen = [(s, o if o.incident in told else replace(o, incident="")) for s, o in seen]
            state, last = seen[-1]
            doubts = _order_doubts(seen)
        if port.lower() in {p.lower() for p in disabled}:
            why.append(
                f"el puerto {port} está deshabilitado administrativamente: su caída no acredita "
                "una falla"
            )
            other.append(last)
            episodes += [(port.lower(), at, name, False, end) for at, name, end in sure]
            continue
        unordered = [x for x, y in doubts if y is last or x is last]
        if unordered:
            why.append(
                f"no se puede determinar el orden de «caído» y «arriba» en el puerto {port} "
                f"({last.at:%H:%M:%S} UTC): no acredita que esté caído ni que se haya recuperado"
            )
            other += [unordered[-1], last]
            episodes += [(port.lower(), at, name, False, end) for at, name, end in sure]
            continue
        mine = [(s, o) for s, o in seen if current and o.incident == current]
        if len(sure) < len(falls):
            # the latest reading is still a reading; the others are history of unknown order
            mine = mine or [(state, last)]
            earlier += [o for _s, o in seen if not o.incident and o is not last]
        earlier += [o for _s, o in seen if o.incident and o.incident != current]
        if state == "down":
            down += [o for s, o in mine if s == "down"]
            earlier += [o for s, o in mine if s != "down"]
        elif state == "up":
            fell = bool(falls)
            why.append(
                f"el puerto {port} se recuperó: su última observación es arriba"
                if fell
                else f"el puerto {port} figura arriba"
            )
            up.append(last)
            up += [o for s, o in mine if s == "down"]
        else:
            why.append(
                f"la última observación del puerto {port} es «{state}» ({last.at:%H:%M:%S} UTC): "
                "no acredita que esté caído ni que se haya recuperado"
            )
            other.append(last)
            earlier += [o for _s, o in mine if o is not last]
        if len(sure) < len(falls):
            doubt = (
                f"en el puerto {port} no se puede determinar el orden de algunos sucesos "
                "anteriores: sus alarmas no se asocian a una caída concreta"
            )
            # it says nothing against a fall that the latest reading shows
            (notes if state == "down" else why).append(doubt)
        episodes += [
            (port.lower(), at, name, state == "down" and name == current, end)
            for at, name, end in sure
        ]
    return PortFact(
        tuple(down),
        tuple(up),
        tuple(why),
        tuple(other),
        tuple(earlier),
        tuple(episodes),
        tuple(unsure),
        tuple(notes),
    )


@dataclass(frozen=True, slots=True)
class Segment:
    """A link without which ``members`` lose every path to an aggregator."""

    near: str  # the side towards the aggregator: the «previous neighbour»
    far: str
    near_ports: tuple[str, ...]
    far_ports: tuple[str, ...]
    members: tuple[str, ...]
    links: int = 1  # parallel links of this adjacency in the map
    unnamed: int = 0  # of those, how many have no port registered on the near side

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
        near_ports = unique_ports(tuple(p for e in parallel for p in e.ports_of(near)))
        far_ports = unique_ports(tuple(p for e in parallel for p in e.ports_of(far)))
        # lines the map counts without a port of their own on the near side: a port that two
        # relations name is one port, not two
        counted: set[str] = set()
        unnamed = 0
        for e in parallel:
            mine = {p.lower() for p in e.ports_of(near)} - counted
            unnamed += max(0, max(e.lines, 1) - len(mine))
            counted |= mine
        links = sum(max(e.lines, 1) for e in parallel)
        out.append(Segment(near, far, near_ports, far_ports, lost, links, unnamed))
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
    other: list[Observation] = field(default_factory=list)  # last readings that decide nothing
    earlier: list[Observation] = field(default_factory=list)
    checks_first: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    basis: list[str] = field(default_factory=list)  # what allows naming the segment
    blockers: list[str] = field(default_factory=list)  # what prevents locating the failure


def _of(members: tuple[str, ...], hosts: dict[str, HostFact], state: str) -> list[str]:
    return [m for m in members if hosts.get(m, HostFact()).state == state]


def _blockers(
    segment: Segment, hosts: dict[str, HostFact], port: PortFact, truncated: bool
) -> list[str]:
    """Everything that keeps ``segment`` from being called probable; empty = it may be."""
    out: list[str] = []
    if truncated:
        out.append(
            "El mapa llegó recortado por sus límites: puede haber rutas o equipos que no se ven."
        )
    answering = _of(segment.members, hosts, RESPONDING)
    if answering:
        out.append(f"Detrás del tramo responde(n): {', '.join(answering)}.")
    unknown = _of(segment.members, hosts, UNKNOWN)
    if unknown:
        out.append(f"No se sabe si responde(n) ahora, detrás del tramo: {', '.join(unknown)}.")
    near = hosts.get(segment.near, HostFact()).state
    if near != RESPONDING:
        why = "tampoco responde" if near == SILENT else "no tiene una observación vigente"
        out.append(f"El vecino anterior {segment.near} {why}.")
    if segment.unnamed:
        out.append(
            f"El mapa registra {segment.links} enlace(s) entre {segment.near} y {segment.far} y "
            f"{segment.unnamed} sin puerto: no se puede saber si queda uno disponible."
        )
    if port.not_down:
        out.append(f"En {segment.near}: {'; '.join(port.not_down)}.")
    elif not port.down:
        out.append(f"No hay una caída vigente observada en el puerto de {segment.near}.")
    return out


def judge(
    target: str,
    edges: list[Edge],
    aggregators: set[str],
    hosts: dict[str, HostFact],
    ports: dict[tuple[str, str], PortFact],
    alive: dict[str, Observation] | None = None,
    truncated: bool = False,
) -> Judgement:
    """``ports[(near, far)]`` is what was observed on ``near``'s port(s) towards ``far``; ``alive``
    the silent hosts that answered by their console (powered, though without management)."""
    alive = alive or {}
    known = {h for e in edges for h in (e.a, e.b)}
    connected = target in _depth(_neighbours(edges), aggregators)
    if target not in known or not aggregators & known or not connected:
        out = Judgement("not_in_map")
        out.headline = (
            "No se puede ubicar el tramo: el mapa no da un camino del nodo a un agregador."
        )
        out.cause = "Causa no determinada."
        out.blockers.append("El mapa no da un camino del nodo a un agregador.")
        if truncated:
            out.blockers.append("El mapa llegó recortado por sus límites.")
        out.missing.append(
            f"Los enlaces físicos entre {target} y un equipo agregador en la fuente de topología."
        )
        return out
    now = hosts.get(target, HostFact())
    if now.state == RESPONDING:
        out = Judgement("uncertain")
        out.headline = (
            "El nodo responde según el último chequeo: no hay una falla vigente que localizar."
        )
        out.cause = (
            "Causa no determinada: la pérdida de gestión que abrió la alarma ya no se observa."
        )
        out.con += [now.seen] if now.seen is not None else []
        out.blockers.append(f"{target} responde la gestión según un chequeo vigente.")
        return out
    path = segments_of(target, edges, aggregators)
    if not path:
        out = Judgement("redundant")
        out.headline = "El mapa registra caminos alternativos: ningún tramo único explica la pérdida de gestión."
        out.cause = "Causa no determinada; un solo corte de enlace no la explicaría según el mapa."
        out.blockers.append("Según el mapa recibido, ningún enlace es imprescindible para el nodo.")
        if truncated:
            out.blockers.append("El mapa llegó recortado por sus límites.")
        out.missing.append(
            f"El estado de todos los puertos de acceso de {target} dentro de la ventana."
        )
        return out
    access = path[-1]
    silent_of = {s: _of(s.members, hosts, SILENT) for s in path}
    answering = {s: _of(s.members, hosts, RESPONDING) for s in path}
    port_of = {s: ports.get((s.near, s.far), PortFact()) for s in path}
    blocked = {s: _blockers(s, hosts, port_of[s], truncated) for s in path}
    # nearest to the aggregator first: the widest segment with nothing against it
    chosen = next((s for s in path if target in s.members and not blocked[s]), None)
    candidates = [s for s in path if not truncated and not answering[s] and len(silent_of[s]) >= 2]
    # where a fall was observed (even one that recovered) is what the report has to explain
    fallen = next((s for s in path if port_of[s].down), None) or next(
        (s for s in path if port_of[s].other or port_of[s].up), None
    )
    shared = next(
        (s for s in candidates if s == fallen),
        None if fallen is not None and port_of[fallen].down else next(iter(candidates), None),
    )
    focus = chosen or shared or fallen or access
    out = Judgement("uncertain", segment=None, access=access)
    seen_port = ports.get((focus.near, focus.far), PortFact())
    out.pro += list(seen_port.down)
    out.con += list(seen_port.up)
    out.other += list(seen_port.other)
    out.earlier += list(seen_port.earlier)
    out.missing += list(seen_port.notes)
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
        seen_fall = bool(port_of[shared].down)
        out.headline = (
            f"Dependencia compartida en {shared.words}: hay una caída observada, pero no basta para señalar el tramo."
            if seen_fall
            else f"Dependencia compartida, sin falla observada en el tramo {shared.words}."
        )
        out.cause = (
            f"Causa no determinada. El mapa registra que {len(silent_of[shared])} equipos sin gestión "
            f"dependen de {shared.words}, "
            + (
                "y lo que falta saber impide atribuirles la caída observada."
                if seen_fall
                else "pero no hay una caída observada en ese tramo."
            )
        )
        out.checks_first = [f"El estado actual del puerto {port_words} de {shared.near}."]
    else:
        out.headline = (
            "Causa no determinada: hay una caída observada, pero no basta para señalar el tramo."
            if port_of.get(focus, PortFact()).down
            else "Causa no determinada: no hay evidencia que señale un tramo de transporte."
        )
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
    if not (seen_port.down or seen_port.up or seen_port.other):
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
    if chosen is not None:
        out.basis = [
            f"El mapa registra que {', '.join(chosen.members)} dependen de {chosen.words}.",
            f"Todos ellos están sin gestión según observaciones vigentes ({len(silent_of[chosen])} de {len(chosen.members)}).",
            f"El vecino anterior {chosen.near} responde.",
            f"La última observación de cada puerto de {chosen.near} hacia el tramo ({port_words}) es caído: "
            + "; ".join(
                f"{o.text.rstrip('.')} ({o.at:%H:%M:%S} UTC, {o.source})"
                for o in {
                    o.port or o.incident: o  # one reading for each port, with or without a start
                    for o in sorted(seen_port.down, key=lambda o: o.at or datetime.min)
                }.values()
                if o.at is not None
            )
            + ".",
        ]
    else:
        out.blockers = blocked[focus]
    if out.verdict != "probable_segment":
        out.missing.append(
            f"La causa en {target}: estado de alimentación o registro local del equipo del momento de la pérdida."
        )
    return out


__all__ = [
    "RESPONDING", "SILENT", "UNKNOWN", "Edge", "HostFact", "Judgement", "Observation", "PortFact",
    "Segment", "judge", "port_fact", "segments_of",
]  # fmt: skip
