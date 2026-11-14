"""What zt-nms shows about the external transport graph (M12, ADR-045): the POP section, the node
section and the path, through the cache. Everything here degrades to a notice, never an error."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.crypto import SecretBox
from ztnms.core.models import DataSource, Node, Site
from ztnms.modules.datasources import cache, queries, service
from ztnms.modules.datasources.cache import Answer
from ztnms.modules.datasources.client import GraphClient, SourceError
from ztnms.modules.datasources.neo4j_type import client_for
from ztnms.modules.datasources.schema import Schema

SOURCE_TYPE = "neo4j"


# --- one fetch per kind of view (each runs a few read queries) -----------------------------------


async def fetch_pop(client: GraphClient, schema: Schema, nemo: str) -> dict[str, Any]:
    place = await queries.site(client, schema, nemo)
    if place is None:
        return {"found": False, "nemo": nemo}
    return {
        "found": True,
        "nemo": nemo,
        "site": place,
        "hosts": await queries.hosts_of_site(client, schema, nemo),
        "links": await queries.links_of_site(client, schema, nemo),
    }


async def fetch_node(
    client: GraphClient, schema: Schema, ip: str | None, names: list[str]
) -> dict[str, Any]:
    """The Host of a zt-nms node: by management IP, and if that finds nothing, by name."""
    host, how = None, None
    if ip:
        host = await queries.host_by_ip(client, schema, ip)
        how = "ip" if host else None
    if host is None:
        for name in names:
            host = await queries.host_by_name(client, schema, name)
            if host:
                how = "nombre"
                break
    if host is None:
        return {"found": False}
    name = host["name"]
    return {
        "found": True,
        "match": how,
        "host": host,
        "links": await queries.links_of_host(client, schema, name),
        "services": await queries.services_of_host(client, schema, name),
        "radios": await queries.radios_of_host(client, schema, name),
    }


MAP_KEY = "map:overview"


async def fetch_overview(client: GraphClient, schema: Schema) -> dict[str, Any]:
    return await queries.overview(client, schema)


async def _map_one(db: AsyncSession, box: SecretBox, source: DataSource) -> dict[str, Any]:
    schema = Schema.from_map(source.schema_map)
    client = _client(source, box)
    try:
        ans = await cache.get(db, source, MAP_KEY, lambda: fetch_overview(client, schema))
    finally:
        await client.close()
    return {"source": source, "overview": ans}


async def map_views(db: AsyncSession, box: SecretBox) -> list[dict[str, Any]]:
    """The whole topology of each active source, for the map (cached; the snapshot refreshes it)."""
    return [await _map_one(db, box, s) for s in await _active(db)]


def pop_key(nemo: str) -> str:
    return f"pop:{nemo}"


def node_key(ip: str | None, names: list[str]) -> str:
    return f"node:{ip or ''}|{'|'.join(sorted(n.lower() for n in names))}"[:290]


def path_key(by: str, a: str, b: str, hops: int, logical: bool) -> str:
    return f"path:{by}:{a}>{b}:{hops}:{int(logical)}"[:290]


# --- the sources a view uses ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SourceView:
    source: DataSource
    answer: Answer


def _names(node: Node) -> list[str]:
    seen: dict[str, None] = {}
    for n in (node.sys_name, node.display_name):
        if n and n.strip():
            seen[n.strip()] = None
    return list(seen)


async def _active(db: AsyncSession) -> list[DataSource]:
    return [s for s in await service.list_sources(db, only_active=True) if s.type == SOURCE_TYPE]


def _client(source: DataSource, box: SecretBox) -> GraphClient:
    return client_for(source, service.decrypt_secret(box, source))


async def _pop_one(
    db: AsyncSession, box: SecretBox, source: DataSource, nemo: str,
    path_to: str | None, max_hops: int, include_logical: bool,
) -> dict[str, Any]:  # fmt: skip
    schema = Schema.from_map(source.schema_map)
    client = _client(source, box)
    try:
        pop = await cache.get(db, source, pop_key(nemo), lambda: fetch_pop(client, schema, nemo))
        path: Answer | None = None
        if path_to and path_to != nemo:
            hops = queries.clamp_hops(max_hops)

            async def find() -> dict[str, Any]:
                return await queries.shortest_path(
                    client, schema, source=nemo, target=path_to, by="site",
                    max_hops=hops, include_logical=include_logical,
                )  # fmt: skip

            key = path_key("site", nemo, path_to, hops, include_logical)
            path = await cache.get(db, source, key, find)
    finally:
        await client.close()
    return {"source": source, "pop": pop, "path": path}


async def pop_views(
    db: AsyncSession, box: SecretBox, nemo: str, *, path_to: str | None = None,
    max_hops: int = 12, include_logical: bool = False,
) -> list[dict[str, Any]]:  # fmt: skip
    """One entry per active source: the POP (hosts, links) and, if asked, the path to a POP."""
    return [
        await _pop_one(db, box, s, nemo, path_to, max_hops, include_logical)
        for s in await _active(db)
    ]


async def _node_one(
    db: AsyncSession, box: SecretBox, source: DataSource, ip: str | None, names: list[str]
) -> dict[str, Any]:
    schema = Schema.from_map(source.schema_map)
    client = _client(source, box)
    try:
        ans = await cache.get(
            db, source, node_key(ip, names), lambda: fetch_node(client, schema, ip, names)
        )
    finally:
        await client.close()
    return {"source": source, "node": ans}


async def node_views(db: AsyncSession, box: SecretBox, node: Node) -> list[dict[str, Any]]:
    ip = str(node.mgmt_ip) if node.mgmt_ip is not None else None
    names = _names(node)
    return [await _node_one(db, box, s, ip, names) for s in await _active(db)]


# --- the snapshot written by the worker -----------------------------------------------------


async def _inherit_coordinates(
    db: AsyncSession, source: DataSource, results: list[tuple[str, Any]]
) -> dict[str, int]:
    """Copy the external place's coordinates to the local POP as a fallback: only where the POP has
    none, or has the ones inherited earlier. An operator's own coordinates are never replaced."""
    from sqlalchemy import select

    from ztnms.core import pops

    counts = {"set": 0, "updated": 0, "same": 0, "manual": 0, "none": 0}
    found = {
        k.removeprefix("pop:"): v["site"]
        for k, v in results
        if k.startswith("pop:") and isinstance(v, dict) and v.get("found")
    }
    if not found:
        return counts
    sites = (await db.execute(select(Site).where(Site.nemonico.in_(list(found))))).scalars()
    for site in sites:
        if site.nemonico is None:
            continue
        place = found[site.nemonico]
        outcome = pops.inherit_coords(site, place.get("lat"), place.get("lon"), source.name)
        counts[outcome] += 1
    return counts


async def snapshot(
    db: AsyncSession, box: SecretBox, source: DataSource, *, concurrency: int = 6
) -> dict[str, Any]:
    """Pre-fill the cache for every POP with a nemonic and every node of zt-nms, so that the
    sections keep answering (with their age) when the source goes down. Read-only on the source."""
    from sqlalchemy import select

    schema = Schema.from_map(source.schema_map)
    client = _client(source, box)
    nemos = [
        n
        for n in (
            await db.execute(select(Site.nemonico).where(Site.nemonico.is_not(None)))
        ).scalars()
        if n
    ]
    nodes = list((await db.execute(select(Node).where(Node.origin != "internal"))).scalars())
    sem = asyncio.Semaphore(concurrency)
    results: list[tuple[str, Any]] = []
    errors: list[str] = []

    async def one(key: str, coro_factory: Any) -> None:
        async with sem:
            try:
                results.append((key, await coro_factory()))
            except SourceError as exc:
                errors.append(str(exc))

    try:
        tasks = [one(pop_key(n), lambda n=n: fetch_pop(client, schema, n)) for n in nemos]
        for node in nodes:
            ip = str(node.mgmt_ip) if node.mgmt_ip is not None else None
            names = _names(node)
            tasks.append(
                one(
                    node_key(ip, names),
                    lambda ip=ip, names=names: fetch_node(client, schema, ip, names),
                )
            )
        tasks.append(one(MAP_KEY, lambda: fetch_overview(client, schema)))
        await asyncio.gather(*tasks)
    finally:
        await client.close()
    for key, payload in results:
        await cache.store(db, source.id, key, payload, origin="snapshot")
    coords = await _inherit_coordinates(db, source, results)
    pruned = await cache.prune(db, source.id)
    await db.flush()
    return {
        "coords": coords,
        "pops": len(nemos),
        "nodes": len(nodes),
        "stored": len(results),
        "errors": len(errors),
        "pruned": pruned,
        "first_error": errors[0] if errors else None,
    }


# --- JSON of the REST views -------------------------------------------------------------


def _state(ans: Answer | None) -> dict[str, Any]:
    if ans is None:
        return {}
    return {"state": ans.state, "age_s": ans.age_s, "error": ans.error, "stored_by": ans.origin}


def pop_json(nemo: str, views: list[dict[str, Any]]) -> dict[str, Any]:
    """The REST body of a POP's transport: one entry per source, each with its state and age."""
    out = []
    for v in views:
        ans: Answer = v["pop"]
        data = ans.data or {}
        entry: dict[str, Any] = {
            "source": v["source"].name,
            "type": v["source"].type,
            **_state(ans),
        }
        entry.update(
            found=bool(data.get("found")),
            site=data.get("site"),
            hosts=data.get("hosts", []),
            links=data.get("links", []),
        )
        if v["path"] is not None:
            entry["path"] = {**_state(v["path"]), **(v["path"].data or {})}
        out.append(entry)
    return {"nemonico": nemo, "sources": out}


def node_json(node_id: int, views: list[dict[str, Any]]) -> dict[str, Any]:
    out = []
    for v in views:
        ans: Answer = v["node"]
        data = ans.data or {}
        entry: dict[str, Any] = {
            "source": v["source"].name,
            "type": v["source"].type,
            **_state(ans),
        }
        entry.update(
            found=bool(data.get("found")),
            match=data.get("match"),
            host=data.get("host"),
            links=data.get("links", []),
            services=data.get("services", []),
            radios=data.get("radios", []),
        )
        out.append(entry)
    return {"node_id": node_id, "sources": out}
