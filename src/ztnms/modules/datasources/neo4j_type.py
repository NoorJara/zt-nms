"""The ``neo4j`` source type: connection test and schema validation (M12, ADR-045)."""

from __future__ import annotations

from typing import Any

from ztnms.core.models import DataSource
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
    return GraphClient(source.uri, source.username, secret, timeout_s=10.0)


async def test(source: DataSource, secret: str | None) -> TestOutcome:
    """Version and node count per label. A source that does not answer is a result, not an error."""
    schema = sch.Schema.from_map(source.schema_map)
    client = client_for(source, secret)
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
