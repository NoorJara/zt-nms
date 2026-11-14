"""M12 / Part 1 and 3 (ADR-045): schema map, read-only guard and client, with a simulated Neo4j."""

from typing import Any

import pytest
from neo4j import READ_ACCESS
from neo4j.exceptions import AuthError, ServiceUnavailable

from ztnms.modules.datasources import schema as sch
from ztnms.modules.datasources import service
from ztnms.modules.datasources.client import (
    GraphClient,
    SourceError,
    WriteRefusedError,
    assert_read_only,
    check_uri,
    count_labels,
)

# --- schema map ---------------------------------------------------------------------------------


def test_the_default_map_is_the_documented_graph() -> None:
    s = sch.Schema.from_map(None)
    assert s.labels["site"] == "Lugar"
    assert s.rels["topology"] == "TOPOLOGY_LINK"
    assert s.props["host"]["brand"] == "marca"
    assert s.physical() == ["RADIO", "FO"]
    assert s.label("site") == "`Lugar`"
    assert s.prop("host", "ip") == "`ip`"


def test_a_map_only_lists_what_differs() -> None:
    s = sch.Schema.from_map({"labels": {"site": "Site"}, "props": {"site": {"name": "nombre"}}})
    assert s.labels["site"] == "Site"
    assert s.labels["host"] == "Host"  # untouched
    assert s.props["site"]["name"] == "nombre"
    assert s.props["site"]["nemo"] == "nemo"


@pytest.mark.parametrize(
    "raw",
    [
        {"labels": {"site": "Lugar) DETACH DELETE (n"}},  # injection through a label
        {"rels": {"topology": "A|B"}},
        {"props": {"host": {"ip": "ip}) //"}}},
        {"props": {"host": {"ip": ""}}},
        {"labels": {"nope": "X"}},  # unknown role
        {"props": {"nope": {"a": "b"}}},
        {"extra": 1},
        {"values": {"physical_link_types": "RADIO"}},
        {"labels": []},
    ],
)
def test_a_bad_schema_map_is_refused(raw: dict[str, Any]) -> None:
    with pytest.raises(sch.SchemaError):
        sch.Schema.from_map(raw)


# --- read-only guard ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cypher",
    [
        "CREATE (n:X)",
        "MATCH (n) SET n.a = 1",
        "MATCH (n) DETACH DELETE n",
        "MERGE (n:X {a: 1})",
        "MATCH (n) REMOVE n.a",
        "match (n) delete n",
        "CALL db.createLabel('X')",
        "CALL apoc.cypher.doIt('x', {})",
        "LOAD CSV FROM 'file:///x' AS r RETURN r",
        "DROP INDEX x",
    ],
)
def test_anything_that_writes_is_refused_before_the_network(cypher: str) -> None:
    with pytest.raises(WriteRefusedError):
        assert_read_only(cypher)


def test_reads_and_quoted_names_pass_the_guard() -> None:
    assert_read_only("MATCH (n:`Lugar` {`nemo`: $nemo}) RETURN n.`nombre_lugar` AS name")
    assert_read_only("MATCH (n:`SET`) RETURN n")  # a label that looks like a keyword, quoted
    assert_read_only("MATCH (n) WHERE n.x = 'create a delete' RETURN n")  # inside a string
    assert_read_only("CALL dbms.components() YIELD name, versions RETURN name, versions")


def test_uri_schemes() -> None:
    assert check_uri("bolt://127.0.0.1:7687") == "bolt://127.0.0.1:7687"
    assert check_uri("neo4j+s://db.example.org") == "neo4j+s://db.example.org"
    for bad in ("http://x", "127.0.0.1:7687", "bolt://", "bolt://a b", ""):
        with pytest.raises(SourceError):
            check_uri(bad)


# --- the client against a simulated driver ------------------------------------------------------


class FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def data(self) -> list[dict[str, Any]]:
        return self._rows


class FakeTx:
    def __init__(self, driver: "FakeDriver") -> None:
        self._d = driver

    async def run(self, cypher: str, params: dict[str, Any]) -> FakeResult:
        self._d.statements.append((cypher, params))
        return FakeResult(self._d.answer(cypher, params))


class FakeSession:
    def __init__(self, driver: "FakeDriver", kwargs: dict[str, Any]) -> None:
        self._d = driver
        driver.session_kwargs.append(kwargs)

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def execute_read(self, work: Any) -> Any:
        if self._d.fail:
            raise self._d.fail
        return await work(FakeTx(self._d))

    async def execute_write(self, work: Any) -> Any:  # a read-only client must never call this
        raise AssertionError("execute_write was called")


class FakeDriver:
    def __init__(self) -> None:
        self.statements: list[tuple[str, dict[str, Any]]] = []
        self.session_kwargs: list[dict[str, Any]] = []
        self.fail: BaseException | None = None
        self.closed = False
        self.counts = {"Lugar": 3, "Host": 7}

    def session(self, **kwargs: Any) -> FakeSession:
        return FakeSession(self, kwargs)

    async def close(self) -> None:
        self.closed = True

    def answer(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        if "dbms.components" in cypher:
            return [{"name": "Neo4j Kernel", "versions": ["2026.07.0"]}]
        for label, n in self.counts.items():
            if f"`{label}`" in cypher:
                return [{"c": n}]
        return [{"c": 0}]


def client_with(driver: FakeDriver) -> GraphClient:
    return GraphClient(
        "bolt://127.0.0.1:7687", "neo4j", "pw-secret", driver_factory=lambda: driver, timeout_s=2
    )


async def test_health_and_counts_use_read_sessions_only() -> None:
    drv = FakeDriver()
    client = client_with(drv)
    health = await client.health()
    assert health.ok
    assert health.version == "2026.07.0"
    counts = await count_labels(client, [("site", "Lugar"), ("host", "Host"), ("vlan", "Vlan")])
    assert counts == {"site": 3, "host": 7, "vlan": 0}
    assert drv.session_kwargs
    assert all(k["default_access_mode"] == READ_ACCESS for k in drv.session_kwargs)


async def test_a_write_never_reaches_the_driver() -> None:
    drv = FakeDriver()
    client = client_with(drv)
    with pytest.raises(WriteRefusedError):
        await client.read("MATCH (n) SET n.x = 1")
    assert not drv.statements


async def test_the_connection_is_rebuilt_once_and_the_error_hides_the_password() -> None:
    first, second = FakeDriver(), FakeDriver()
    first.fail = ServiceUnavailable("lost pw-secret")
    drivers = iter([first, second])
    client = GraphClient(
        "bolt://127.0.0.1:7687", "neo4j", "pw-secret", driver_factory=lambda: next(drivers)
    )
    rows = await client.read("MATCH (n:`Lugar`) RETURN count(n) AS c")
    assert rows == [{"c": 3}]  # recovered on the second driver
    assert first.closed
    # a source that stays down is an error without the password
    down = FakeDriver()
    down.fail = ServiceUnavailable("cannot reach, password pw-secret")
    client2 = client_with(down)
    client2._factory = lambda: down
    health = await client2.health()
    assert not health.ok
    assert health.error is not None
    assert "pw-secret" not in health.error
    assert "sin respuesta" in health.error
    assert "pw-secret" not in repr(client2)


async def test_a_refused_login_is_reported_as_such() -> None:
    drv = FakeDriver()
    drv.fail = AuthError("bad credentials")
    health = await client_with(drv).health()
    assert not health.ok
    assert health.error is not None
    assert "credenciales rechazadas" in health.error


# --- the form ------------------------------------------------------------------------------------


def test_the_form_is_validated() -> None:
    form = {"name": "g", "uri": "bolt://127.0.0.1:7687", "cache_ttl_s": "300"}
    data = service.parse_form(form)
    assert data.cache_ttl_s == 300
    assert data.sync_interval_s == 21600
    assert not data.active
    for bad in ({"cache_ttl_s": "-1"}, {"cache_ttl_s": "x"}, {"sync_interval_s": "10"}):
        with pytest.raises(service.SourceFormError):
            service.parse_form({**form, **bad})
    with pytest.raises(service.SourceFormError):
        service._validated(service.parse_form({**form, "uri": "http://x"}))
    with pytest.raises(service.SourceFormError):
        service._validated(service.parse_form({**form, "schema_map": "{not json"}))
    with pytest.raises(service.SourceFormError):
        service._validated(
            service.parse_form({**form, "schema_map": '{"labels": {"site": "x) DELETE"}}'})
        )
