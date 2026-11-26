"""Bounded, directed SPF over an explicitly supplied OSPF area snapshot."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from heapq import heappop, heappush
from ipaddress import IPv4Address
from typing import Annotated, Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

SiteCode = Annotated[str, Field(min_length=1, max_length=20, pattern=r"^[A-Z0-9_-]+$")]
Interface = Annotated[str, Field(min_length=1, max_length=128)]
MAX_PATHS = 4


class Router(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: IPv4Address
    site: SiteCode | None = None


class Adjacency(BaseModel):
    model_config = ConfigDict(extra="forbid")
    local: IPv4Address
    remote: IPv4Address
    interface: Interface
    metric: int = Field(ge=1, le=65535)
    # Multi-area snapshots (inter-area): the OSPF area this adjacency belongs to. Unset everywhere
    # means a single-area snapshot, where ``Snapshot.area`` is the area.
    area: IPv4Address | None = None

    def key(self) -> tuple[IPv4Address, IPv4Address, str]:
        return self.local, self.remote, self.interface


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    area: IPv4Address
    observed_at: AwareDatetime
    routers: list[Router] = Field(min_length=2, max_length=128)
    links: list[Adjacency] = Field(max_length=1024)

    @model_validator(mode="after")
    def validate_graph(self) -> Snapshot:
        ids = {r.id for r in self.routers}
        if len(ids) != len(self.routers):
            raise ValueError("La captura contiene router IDs repetidos.")
        if len({x.key() for x in self.links}) != len(self.links):
            raise ValueError("La captura contiene adyacencias repetidas.")
        if any(
            x.local not in ids or x.remote not in ids or x.local == x.remote for x in self.links
        ):
            raise ValueError("Una adyacencia no identifica dos routers válidos de la captura.")
        return self


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot: Snapshot
    origin: IPv4Address
    target: IPv4Address
    failure: Adjacency | None = None
    source_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_selection(self) -> Comparison:
        ids = {r.id for r in self.snapshot.routers}
        if self.origin not in ids or self.target not in ids or self.origin == self.target:
            raise ValueError("Elija dos routers distintos de la captura.")
        if self.failure and self.failure not in self.snapshot.links:
            raise ValueError("La adyacencia a excluir no está en la captura.")
        return self


def _spf(
    links: list[Adjacency],
    start: IPv4Address,
    failure: Adjacency | None = None,
) -> tuple[dict[IPv4Address, int], dict[IPv4Address, list[Adjacency]]]:
    outgoing: dict[IPv4Address, list[Adjacency]] = defaultdict(list)
    for link in sorted(links, key=Adjacency.key):
        if link != failure:
            outgoing[link.local].append(link)
    costs = {start: 0}
    previous: dict[IPv4Address, list[Adjacency]] = {}
    queue = [(0, start)]
    while queue:
        cost, node = heappop(queue)
        if costs[node] != cost:
            continue
        for link in outgoing[node]:
            option = cost + link.metric
            prior = costs.get(link.remote)
            if prior is None or option < prior:
                costs[link.remote] = option
                previous[link.remote] = [link]
                heappush(queue, (option, link.remote))
            elif prior == option:
                previous[link.remote].append(link)
    return costs, previous


def _paths(
    start: IPv4Address,
    target: IPv4Address,
    costs: dict[IPv4Address, int],
    previous: dict[IPv4Address, list[Adjacency]],
) -> list[list[Adjacency]]:
    if target not in costs:
        return []
    paths: list[list[Adjacency]] = []
    pending: list[tuple[IPv4Address, list[Adjacency]]] = [(target, [])]
    while pending and len(paths) <= MAX_PATHS:
        at, path = pending.pop()
        if at == start:
            paths.append(list(reversed(path)))
        else:
            pending.extend((edge.local, [*path, edge]) for edge in reversed(previous[at]))
    return paths


BACKBONE = IPv4Address(0)  # area 0.0.0.0


def is_multi_area(graph: Snapshot) -> bool:
    return any(link.area is not None for link in graph.links)


def _areas_of(graph: Snapshot, router: IPv4Address) -> set[IPv4Address]:
    return {
        link.area
        for link in graph.links
        if link.area is not None and router in (link.local, link.remote)
    }


def _routes_multi(
    graph: Snapshot, origin: IPv4Address, target: IPv4Address, failure: Adjacency | None
) -> tuple[dict[IPv4Address, int], int | None, list[list[Adjacency]]]:
    """(costs from the origin inside the winning scope, cost to the target, paths) with OSPF's
    area rules: an intra-area route always beats an inter-area one, and an inter-area route goes
    origin area -> backbone (area 0) -> target area, crossing areas only at an ABR."""
    links = [x for x in graph.links if x != failure]
    shared = _areas_of(graph, origin) & _areas_of(graph, target)
    if shared:  # intra-area: the cheapest shared area, never leaving it
        best: tuple[int, IPv4Address] | None = None
        for area in sorted(shared):
            costs, _ = _spf([x for x in links if x.area == area], origin)
            if target in costs and (best is None or costs[target] < best[0]):
                best = (costs[target], area)
        if best is None:
            return {}, None, []
        scoped = [x for x in links if x.area == best[1]]
        costs, previous = _spf(scoped, origin)
        return costs, costs[target], _paths(origin, target, costs, previous)
    o_area = next(iter(sorted(_areas_of(graph, origin) - {BACKBONE})), None)
    t_area = next(iter(sorted(_areas_of(graph, target) - {BACKBONE})), None)
    ids = {r.id for r in graph.routers}
    index: dict[tuple[IPv4Address, int], IPv4Address] = {}

    def vid(router: IPv4Address, stage: int) -> IPv4Address:  # a private id per (router, stage)
        return index.setdefault((router, stage), IPv4Address(0x0A000000 + len(index) + 1))

    expanded: list[Adjacency] = []
    original: dict[tuple[IPv4Address, IPv4Address, str], Adjacency] = {}
    for link in links:
        for stage in (0, 1, 2):
            nxt = None
            if stage == 0 and o_area is not None:
                nxt = 0 if link.area == o_area else 1 if link.area == BACKBONE else None
            elif stage == 1:
                nxt = 1 if link.area == BACKBONE else 2 if link.area == t_area else None
            elif stage == 2:
                nxt = 2 if link.area == t_area else None
            if nxt is None:
                continue
            e = Adjacency(local=vid(link.local, stage), remote=vid(link.remote, nxt),
                          interface=link.interface, metric=link.metric)  # fmt: skip
            expanded.append(e)
            original[e.key()] = link
    start_stage = 0 if o_area is not None else 1
    start = vid(origin, start_stage)
    costs, previous = _spf(expanded, start)
    ends = []
    if BACKBONE in _areas_of(graph, target) or t_area is None:
        ends.append(vid(target, 1))
    if t_area is not None:
        ends.append(vid(target, 2))
    reach = [(costs[e], e) for e in ends if e in costs]
    if not reach:
        return {}, None, []
    cost, end = min(reach)
    paths = _paths(start, end, costs, previous)
    translated = [[original[e.key()] for e in path] for path in paths]
    back = {v: r for (r, _), v in index.items()}
    plain = {back[v]: c for v, c in costs.items() if v in back}
    _ = ids
    return plain, cost, translated


def compare(request: Comparison) -> dict[str, Any]:
    graph = request.snapshot
    if is_multi_area(graph):
        return _compare_multi(request)
    costs, previous = _spf(graph.links, request.origin)
    primary = _paths(request.origin, request.target, costs, previous)
    failure = request.failure or (primary[0][0] if primary else None)
    after, alternates = _spf(graph.links, request.origin, failure)
    alternate = _paths(request.origin, request.target, after, alternates) if failure else []
    site_of = {r.id: r.site for r in graph.routers}

    def format_paths(paths: list[list[Adjacency]]) -> list[list[dict[str, Any]]]:
        return [
            [{**link.model_dump(mode="json"), "local_site": site_of[link.local],
              "remote_site": site_of[link.remote]} for link in path]
            for path in paths[:MAX_PATHS]
        ]  # fmt: skip

    observed: datetime = graph.observed_at
    return {
        "area": str(graph.area), "observed_at": observed.isoformat(),
        "origin": str(request.origin), "target": str(request.target),
        "cost": costs.get(request.target), "routes": format_paths(primary),
        "routes_truncated": len(primary) > MAX_PATHS,
        "failure": failure.model_dump(mode="json") if failure else None,
        "alternate_cost": after.get(request.target) if failure else None,
        "alternates": format_paths(alternate), "alternates_truncated": len(alternate) > MAX_PATHS,
        "unreachable_after_failure": sorted(str(router) for router in costs.keys() - after.keys()),
    }  # fmt: skip


def _compare_multi(request: Comparison) -> dict[str, Any]:
    graph = request.snapshot
    costs, cost, primary = _routes_multi(graph, request.origin, request.target, None)
    failure = request.failure or (primary[0][0] if primary else None)
    after, after_cost, alternate = (
        _routes_multi(graph, request.origin, request.target, failure) if failure else ({}, None, [])
    )
    site_of = {r.id: r.site for r in graph.routers}

    def fmt(paths: list[list[Adjacency]]) -> list[list[dict[str, Any]]]:
        return [
            [{**x.model_dump(mode="json"), "local_site": site_of[x.local],
              "remote_site": site_of[x.remote]} for x in path]
            for path in paths[:MAX_PATHS]
        ]  # fmt: skip

    def inter_area(paths: list[list[Adjacency]]) -> bool:
        return bool(paths) and len({x.area for x in paths[0]}) > 1

    observed: datetime = graph.observed_at
    return {
        "area": str(graph.area), "observed_at": observed.isoformat(),
        "origin": str(request.origin), "target": str(request.target),
        "multi_area": True, "inter_area": inter_area(primary),
        "cost": cost, "routes": fmt(primary), "routes_truncated": len(primary) > MAX_PATHS,
        "failure": failure.model_dump(mode="json") if failure else None,
        "alternate_cost": after_cost if failure else None,
        "alternate_inter_area": inter_area(alternate),
        "alternates": fmt(alternate), "alternates_truncated": len(alternate) > MAX_PATHS,
        "unreachable_after_failure": sorted(
            str(r) for r in costs.keys() - after.keys() if r != request.origin
        ) if failure and not alternate else [],
    }  # fmt: skip
