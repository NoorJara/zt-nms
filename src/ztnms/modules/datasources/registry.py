"""Source types (M12, ADR-045). A type says how to connect, test and sync a kind of external source.

Today only ``neo4j`` exists. Zabbix and PRTG (M14) add a type here; the list, the form, the
status and the audit are the same for every type, so nothing else changes.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ztnms.core.models import DataSource


@dataclass(frozen=True, slots=True)
class TestOutcome:
    ok: bool
    version: str | None = None
    counts: dict[str, int] | None = None
    error: str | None = None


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
