"""The ``neo4j`` source type: connection test and schema validation (M12, ADR-045)."""

from __future__ import annotations

from typing import Any

from ztnms.core.models import DataSource
from ztnms.modules.datasources import queries
from ztnms.modules.datasources import schema as sch
from ztnms.modules.datasources.client import (
    GraphClient,
    SourceError,
    check_uri,
    count_labels,
)
from ztnms.modules.datasources.registry import TestOutcome


def default_schema() -> dict[str, Any]:
    return sch.default_schema()


def validate_schema(raw: dict[str, Any]) -> dict[str, Any]:
    """The map as the operator wrote it (only what differs), after checking it is valid."""
    try:
        sch.Schema.from_map(raw)
    except sch.SchemaError as exc:
        raise ValueError(str(exc)) from None
    return raw


def validate_uri(uri: str) -> str:
    try:
        return check_uri(uri.strip())
    except SourceError as exc:
        raise ValueError(str(exc)) from None


def client_for(source: DataSource, secret: str | None) -> GraphClient:
    if source.secret_enc and secret is None:
        raise SourceError(
            "La contraseña guardada no se puede usar con este servidor (es anterior, está dañada "
            "o es de otra clave): vuelva a escribirla."
        )
    return GraphClient(source.uri, source.username, secret, timeout_s=10.0)


async def test(source: DataSource, secret: str | None) -> TestOutcome:
    """Version and node count per label. A source that does not answer is a result, not an error."""
    schema = sch.Schema.from_map(source.schema_map)
    try:
        client = client_for(source, secret)
    except SourceError as exc:
        return TestOutcome(False, error=str(exc))
    try:
        health = await client.health()
        if not health.ok:
            return TestOutcome(False, error=health.error)
        try:
            counts = await count_labels(client, schema.labels_to_count())
        except SourceError as exc:
            return TestOutcome(False, version=health.version, error=str(exc))
        return TestOutcome(True, version=health.version, counts=counts)
    finally:
        await client.close()


class Neo4jTransport:
    """The transport layer read from a Neo4j graph (see ``registry.TransportAdapter``)."""

    async def _run(self, source: DataSource, secret: str | None, fn: Any) -> Any:
        schema = sch.Schema.from_map(source.schema_map)
        client = client_for(source, secret)
        try:
            return await fn(client, schema)
        finally:
            await client.close()

    async def pop(self, source: DataSource, secret: str | None, nemo: str) -> dict[str, Any]:
        async def go(client: GraphClient, schema: sch.Schema) -> dict[str, Any]:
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

        out: dict[str, Any] = await self._run(source, secret, go)
        return out

    async def node(
        self, source: DataSource, secret: str | None, ip: str | None, names: list[str]
    ) -> dict[str, Any]:
        """The Host of a zt-nms node: by management IP, and if that finds nothing, by name."""

        async def go(client: GraphClient, schema: sch.Schema) -> dict[str, Any]:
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

        out: dict[str, Any] = await self._run(source, secret, go)
        return out

    async def area(
        self, source: DataSource, secret: str | None, ip: str | None, names: list[str]
    ) -> dict[str, Any]:
        """The physical neighbourhood of a zt-nms node (matched like ``node``)."""

        async def go(client: GraphClient, schema: sch.Schema) -> dict[str, Any]:
            host = await queries.host_by_ip(client, schema, ip) if ip else None
            for name in names:
                if host is None:
                    host = await queries.host_by_name(client, schema, name)
            if host is None:
                return {"found": False}
            return await queries.area_of_host(client, schema, host["name"])

        out: dict[str, Any] = await self._run(source, secret, go)
        return out

    async def overview(self, source: DataSource, secret: str | None) -> dict[str, Any]:
        out: dict[str, Any] = await self._run(
            source, secret, lambda client, schema: queries.overview(client, schema)
        )
        return out

    async def path(
        self, source: DataSource, secret: str | None, *, origin: str, target: str,
        max_hops: int, include_logical: bool,
    ) -> dict[str, Any]:  # fmt: skip
        out: dict[str, Any] = await self._run(
            source,
            secret,
            lambda client, schema: queries.shortest_path(
                client, schema, source=origin, target=target, by="site",
                max_hops=max_hops, include_logical=include_logical,
            ),
        )  # fmt: skip
        return out


TRANSPORT = Neo4jTransport()
