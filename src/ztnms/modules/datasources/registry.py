"""Source types (M12, ADR-045). A type says how to connect, test and sync a kind of external source.

Today only ``neo4j`` exists. Zabbix and PRTG (M14) add a type here; the list, the form, the
status and the audit are the same for every type, so nothing else changes.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from ztnms.core.models import DataSource


@dataclass(frozen=True, slots=True)
class TestOutcome:
    __test__ = False  # not a pytest test class, whatever its name
    ok: bool
    version: str | None = None
    counts: dict[str, int] | None = None
    error: str | None = None


class TransportAdapter(Protocol):
    """What a source of the TRANSPORT layer gives zt-nms (equipment, links, coordinates of a place).

    The layer is an enrichment over a POP/node that already exists; it never defines them. A source
    type that can feed it implements these four reads and returns the shapes below, so the POP
    page, the node page, the map and the coordinate fallback do not know which system answered:

    * ``pop``: ``{"found": bool, "nemo", "site": {nemo, name, region, comuna, lat, lon, status},
      "hosts": [{name, ip, brand, model, tech, kind, is_agg, family, ...}],
      "links": [{local, remote, remote_site, techs, link_types, kind, local_ports, ...}]}``
    * ``node``: ``{"found": bool, "match", "host", "links", "services", "radios"}``
    * ``overview``: ``{"places": [{nemo, name, lat, lon, hosts: [...]}], "links": [{a, b, techs,
      kind, link_types, count, links: [...]}]}`` (the whole topology, for the map)
    * ``area``: ``{"found": bool, "host", "hosts": {name: host},
      "links": [{a, b, a_ports, b_ports}], "truncated"}``:
      the physical neighbourhood of a node up to the aggregators (ADR-097).
    * ``path``: ``{"found": bool, "hops", "sites", "hosts", "links"}`` between two places.

    Every method is read-only and raises ``SourceError`` when the source does not answer.
    """

    async def pop(self, source: DataSource, secret: str | None, nemo: str) -> dict[str, Any]: ...

    async def node(
        self, source: DataSource, secret: str | None, ip: str | None, names: list[str]
    ) -> dict[str, Any]: ...

    async def area(
        self, source: DataSource, secret: str | None, ip: str | None, names: list[str]
    ) -> dict[str, Any]: ...

    async def overview(self, source: DataSource, secret: str | None) -> dict[str, Any]: ...

    async def path(
        self, source: DataSource, secret: str | None, *, origin: str, target: str,
        max_hops: int, include_logical: bool,
    ) -> dict[str, Any]: ...  # fmt: skip


@dataclass(frozen=True, slots=True)
class SourceType:
    key: str
    label: str
    uri_hint: str
    default_schema: Callable[[], dict[str, Any]]
    validate_schema: Callable[[dict[str, Any]], dict[str, Any]]  # raises ValueError
    validate_uri: Callable[[str], str]  # raises ValueError
    # (source, plaintext secret) -> outcome. Never raises for an unreachable source.
    test: Callable[[DataSource, str | None], Awaitable[TestOutcome]]
    # None: not a source of the transport layer (a future Zabbix/PRTG importer may not be)
    transport: TransportAdapter | None = None


def _neo4j() -> SourceType:
    from ztnms.modules.datasources import neo4j_type

    return SourceType(
        key="neo4j",
        label="Neo4j (grafo de transporte, solo lectura)",
        uri_hint="bolt://host:7687",
        default_schema=neo4j_type.default_schema,
        validate_schema=neo4j_type.validate_schema,
        validate_uri=neo4j_type.validate_uri,
        test=neo4j_type.test,
        transport=neo4j_type.TRANSPORT,
    )


_BUILDERS: dict[str, Callable[[], SourceType]] = {"neo4j": _neo4j}


def types() -> dict[str, SourceType]:
    return {key: build() for key, build in _BUILDERS.items()}


def get(key: str) -> SourceType:
    if key not in _BUILDERS:
        raise ValueError(f"tipo de fuente desconocido: {key}")
    return _BUILDERS[key]()


def schema_json(source: DataSource) -> str:
    return json.dumps(source.schema_map or {}, indent=2, ensure_ascii=False)
