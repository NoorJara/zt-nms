"""Async, READ-ONLY client of a Neo4j graph (M12, ADR-045).

Only read sessions and ``execute_read`` are used, and every statement goes through
:func:`assert_read_only` first, so even a bug in a query builder cannot write to the graph. The
driver is created on first use and recreated once if the connection is lost (reconnection).
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from neo4j import READ_ACCESS

from ztnms.core.logging import get_logger

log = get_logger("ztnms.datasources")

# Direct connections only: a routing scheme (neo4j://) makes the driver follow the server addresses
# the cluster announces and send the password to them, not just to the address that was configured.
# bolt+s verifies the server certificate (so the name is proved to be the server); bolt+ssc accepts
# any certificate and is not allowed. Plain bolt has no proof of identity at all: only for an
# address written as a number (or localhost), which no name resolution can redirect.
SCHEMES = ("bolt", "bolt+s")
WRITE_WORDS = re.compile(
    r"\b(CREATE|INSERT|MERGE|SET|DELETE|DETACH|NODETACH|REMOVE|DROP|LOAD|FOREACH|"
    r"GRANT|DENY|REVOKE|ALTER|RENAME|TERMINATE|USE|START|STOP|ENABLE|DISABLE)\b",
    re.IGNORECASE,
)
_COMPONENTS = "CALL dbms.components() YIELD name, versions RETURN name, versions"
_READ_START = re.compile(r"^(?:OPTIONAL\s+)?MATCH\b", re.IGNORECASE)
_CALL = re.compile(r"\bCALL\b", re.IGNORECASE)
_QUOTED = re.compile(r"`(?:[^`]|``)*`|'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")


class SourceError(Exception):
    """The source cannot be used: not reachable, refused the login, or the query was refused."""


class WriteRefusedError(SourceError):
    """A statement that is not read-only was handed to the client. Never reaches the network."""


def assert_read_only(cypher: str) -> None:
    """Accept the built-in read query shapes. Operator data travels as parameters."""
    if " ".join(cypher.split()).lower() == _COMPONENTS.lower():
        return
    bare = _QUOTED.sub("?", cypher).strip()
    if (
        not _READ_START.match(bare)
        or any(token in bare for token in (";", "//", "/*", chr(96), "'", '"'))
        or re.search(r"\\u[0-9a-f]{4}", cypher, re.I)
        or _CALL.search(bare)
    ):
        raise WriteRefusedError("statement refused (read-only client): unsupported query shape")
    found = WRITE_WORDS.search(bare)
    if found:
        raise WriteRefusedError(f"statement refused (read-only client): {found.group(1).upper()}")


def _fixed_address(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def check_uri(uri: str) -> str:
    try:
        parsed = urlsplit(uri)
        valid = (
            "://" in uri
            and parsed.scheme in SCHEMES
            and parsed.hostname
            and parsed.username is None
            and not parsed.fragment
            and (parsed.port is None or parsed.port > 0)
            and not any(c.isspace() or ord(c) < 32 for c in uri)
        )
    except ValueError:
        valid = False
    if valid and parsed.scheme == "bolt" and not _fixed_address(parsed.hostname or ""):
        valid = False
    if not valid:
        raise SourceError(
            "URI Neo4j no válida. Use bolt+s:// (certificado verificado), o bolt:// solo con una "
            "dirección numérica; sin enrutamiento ni credenciales en la URI."
        )
    return uri


@dataclass(frozen=True, slots=True)
class Health:
    ok: bool
    version: str | None = None
    error: str | None = None


DriverFactory = Callable[[], Any]


class GraphClient:
    """One source. ``driver_factory`` lets unit tests inject a simulated driver."""

    def __init__(
        self,
        uri: str,
        user: str | None,
        password: str | None,
        *,
        database: str | None = None,
        timeout_s: float = 10.0,
        driver_factory: DriverFactory | None = None,
    ) -> None:
        self._uri = check_uri(uri)
        self._auth: tuple[str, str] | None = (user, password or "") if user else None
        self._password = password or ""
        self._database = database
        self._timeout = timeout_s
        self._factory = driver_factory
        self._driver: Any | None = None

    def __repr__(self) -> str:
        return "GraphClient(read-only)"

    def _clean(self, exc: BaseException) -> str:
        text = f"{type(exc).__name__}: {exc}".strip()
        if self._password:
            text = text.replace(self._password, "***")
        return text[:300]

    def _make(self) -> Any:
        if self._factory is not None:
            return self._factory()
        from neo4j import AsyncGraphDatabase

        return AsyncGraphDatabase.driver(
            self._uri,
            auth=self._auth,
            connection_timeout=min(self._timeout, 10.0),
            connection_acquisition_timeout=min(self._timeout, 10.0),
            max_connection_lifetime=300,
            # a dead source must fail in seconds (the driver retries transient errors for 30 s
            # by default, and a page would wait for it)
            max_transaction_retry_time=1.0,
        )

    async def close(self) -> None:
        driver, self._driver = self._driver, None
        if driver is not None:
            try:
                await driver.close()
            except Exception as exc:  # closing a dead driver may fail; nothing to recover
                log.debug("datasource_close_failed", error=type(exc).__name__)

    async def _once(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        if self._driver is None:
            self._driver = self._make()

        async def work(tx: Any) -> list[dict[str, Any]]:
            result = await tx.run(cypher, params)
            rows: list[dict[str, Any]] = await result.data()
            return rows

        kwargs: dict[str, Any] = {"default_access_mode": READ_ACCESS}
        if self._database:
            kwargs["database"] = self._database
        async with self._driver.session(**kwargs) as session:
            rows: list[dict[str, Any]] = await asyncio.wait_for(
                session.execute_read(work), timeout=self._timeout
            )
            return rows

    async def read(self, cypher: str, **params: Any) -> list[dict[str, Any]]:
        """Run a read-only statement. One reconnection attempt when the connection is lost."""
        assert_read_only(cypher)
        from neo4j.exceptions import AuthError, Neo4jError, ServiceUnavailable, SessionExpired

        for attempt in (1, 2):
            try:
                return await self._once(cypher, params)
            except (ServiceUnavailable, SessionExpired, OSError, TimeoutError) as exc:
                await self.close()  # the next attempt builds a new driver
                if attempt == 2:
                    raise SourceError(f"sin respuesta: {self._clean(exc)}") from None
            except AuthError as exc:
                raise SourceError(f"credenciales rechazadas: {self._clean(exc)}") from None
            except Neo4jError as exc:
                raise SourceError(f"consulta rechazada: {self._clean(exc)}") from None
        raise AssertionError("unreachable")  # pragma: no cover

    async def health(self) -> Health:
        try:
            rows = await self.read(_COMPONENTS)
        except SourceError as exc:
            return Health(False, error=str(exc))
        versions = next((r.get("versions") for r in rows if r.get("name") == "Neo4j Kernel"), None)
        version = versions[0] if versions else None
        return Health(True, version=str(version) if version else None)


async def count_labels(client: GraphClient, labels: list[tuple[str, str]]) -> dict[str, int]:
    """Nodes per label (role -> count). Labels come from a validated schema map."""
    out: dict[str, int] = {}
    for role, label in labels:
        rows = await client.read(f"MATCH (n:`{label}`) RETURN count(n) AS c")
        out[role] = int(rows[0]["c"]) if rows else 0
    return out
