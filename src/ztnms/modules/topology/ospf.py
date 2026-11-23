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


def compare(request: Comparison) -> dict[str, Any]:
    graph = request.snapshot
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
