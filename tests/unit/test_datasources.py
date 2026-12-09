"""M12 / Part 1 and 3 (ADR-045): schema map, read-only guard and client, with a simulated Neo4j."""

from typing import Any

import pytest
from cryptography.fernet import Fernet
from neo4j import READ_ACCESS
from neo4j.exceptions import AuthError, ServiceUnavailable

from ztnms.modules.datasources import schema as sch
from ztnms.modules.datasources import service, transport
from ztnms.modules.datasources.client import (
    GraphClient,
    SourceError,
    WriteRefusedError,
    assert_read_only,
    check_uri,
    count_labels,
)

# --- schema map ---------------------------------------------------------------------------------


def test_site_path_cache_key_preserves_short_keys_and_separates_ambiguous_paths() -> None:
    key = transport.path_key
    assert key("site", "A", "B", 12, False) == "path:site:A>B:12:0"
    cases = [
        ("A>B", "C", 12, False),
        ("A", "B>C", 12, False),
        ("A", "X" * 300 + "B", 12, False),
        ("A", "X" * 300 + "C", 12, False),
        ("A", "X" * 300 + "C", 30, False),
        ("A", "X" * 300 + "C", 30, True),
        ("X" * 300 + "C", "A", 30, True),
    ]
    keys = [key("site", *case) for case in cases]
    assert len(set(keys)) == len(cases)
    assert all(len(value) <= 290 for value in keys)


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
        "MATCH (n) INSERT (m:Device)",
        "MATCH (n) CALL { RETURN n } RETURN n",
        "MATCH (n) RETURN n; MATCH (m) RETURN m",
        "CYPHER runtime=parallel MATCH (n) RETURN n",
        r"MATCH (n) S\u0045T n.x = 1",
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
    assert check_uri("bolt+s://db.example.org") == "bolt+s://db.example.org"
    assert check_uri("bolt://localhost:7687") == "bolt://localhost:7687"
    assert check_uri("bolt://[::1]:7687") == "bolt://[::1]:7687"
    # no proof of identity: not with a certificate that is not verified, nor plain over a name
    # that name resolution could point elsewhere
    for weak in ("bolt+ssc://db.example.org", "bolt://db.example.org:7687"):
        with pytest.raises(SourceError):
            check_uri(weak)
    for routing in ("neo4j://db.example.org", "neo4j+s://db.example.org", "neo4j+ssc://x"):
        with pytest.raises(SourceError):  # a cluster could announce other servers for the password
            check_uri(routing)
    for bad in (
        "http://x",
        "127.0.0.1:7687",
        "bolt://",
        "bolt://a b",
        "",
        "bolt://user:secret@host:7687",
        "bolt://[broken",
        "bolt://host:99999",
    ):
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


# --- queries: built from the schema map, values as parameters, tolerant of nulls ------------------

from ztnms.modules.datasources import queries as q  # noqa: E402


class Recorder:
    """Stands in for GraphClient: records the statements and answers with canned rows."""

    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = rows or []
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def read(self, cypher: str, **params: Any) -> list[dict[str, Any]]:
        assert_read_only(cypher)
        self.calls.append((cypher, params))
        return self.rows


async def test_queries_use_the_names_of_the_map_and_parameters_for_values() -> None:
    rec = Recorder()
    custom = sch.Schema.from_map(
        {"labels": {"site": "Site", "host": "Device"}, "rels": {"located_in": "AT"},
         "props": {"site": {"nemo": "code"}}}
    )  # fmt: skip
    await q.hosts_of_site(rec, custom, "ZL001")  # type: ignore[arg-type]
    cypher, params = rec.calls[0]
    assert "`Site`" in cypher
    assert "`Device`" in cypher
    assert "`AT`" in cypher
    assert "s.`code` = $nemo" in cypher
    assert "Lugar" not in cypher
    assert "Host" not in cypher.replace("Device", "")
    assert params == {"nemo": "ZL001"}
    assert "ZL001" not in cypher  # the value is never in the text


async def test_every_query_is_plain_read_only_cypher_without_apoc() -> None:
    s = sch.Schema.from_map(None)
    rec = Recorder()
    await q.site(rec, s, "X")  # type: ignore[arg-type]
    await q.hosts_of_site(rec, s, "X")  # type: ignore[arg-type]
    await q.links_of_host(rec, s, "h")  # type: ignore[arg-type]
    await q.links_of_site(rec, s, "X")  # type: ignore[arg-type]
    await q.radios_of_host(rec, s, "h")  # type: ignore[arg-type]
    await q.services_of_host(rec, s, "h")  # type: ignore[arg-type]
    await q.host_by_ip(rec, s, "1.1.1.1")  # type: ignore[arg-type]
    await q.host_by_name(rec, s, "h")  # type: ignore[arg-type]
    await q.shortest_path(rec, s, source="a", target="b")  # type: ignore[arg-type]
    await q.shortest_path(rec, s, source="A", target="B", by="site")  # type: ignore[arg-type]
    assert len(rec.calls) == 10
    for cypher, _params in rec.calls:
        assert "apoc" not in cypher.lower()
        assert_read_only(cypher)


async def test_neighbours_walk_both_relations_in_both_directions() -> None:
    rec = Recorder()
    await q.links_of_host(rec, sch.Schema.from_map(None), "h")  # type: ignore[arg-type]
    cypher = rec.calls[0][0]
    assert "[r:`TOPOLOGY_LINK`|`RadioLink`]-(o:" in cypher  # no arrow: both directions


async def test_path_preserves_ordered_dependencies_and_unknown_location() -> None:
    rec = Recorder(
        [
            {
                "hosts": [{"name": "A"}, {"name": "X"}, {"name": "B"}],
                "sites": ["SITE-A", None, "SITE-B"],
                "hops": 2,
                "links": [
                    {"rel": "TOPOLOGY_LINK", "props": {"link_types": ["FO"]}},
                    {"rel": "RadioLink", "props": {}},
                ],
            }
        ]
    )
    result = await q.shortest_path(  # type: ignore[arg-type]
        rec, sch.Schema.from_map(None), by="site", source="SITE-A", target="SITE-B"
    )
    assert result["hop_sites"] == ["SITE-A", None, "SITE-B"]
    assert result["sites"] == ["SITE-A", "SITE-B"]
    assert [(link["from_host"], link["to_host"]) for link in result["links"]] == [
        ("A", "X"),
        ("X", "B"),
    ]
    assert [link["kind"] for link in result["links"]] == ["physical", "physical"]


async def test_the_path_is_physical_by_default_and_the_hop_cap_is_an_integer() -> None:
    s = sch.Schema.from_map(None)
    rec = Recorder()
    await q.shortest_path(rec, s, source="ZL001", target="ZL004", by="site", max_hops=4)  # type: ignore[arg-type]
    await q.shortest_path(rec, s, source="ZL001", target="ZL004", by="site", include_logical=True)  # type: ignore[arg-type]
    (c1, p1), (_c2, p2) = rec.calls
    assert p1["allowed"] == ["FO", "RADIO"]  # physical only
    assert p2["allowed"] == ["FO", "RADIO", "SERVICE_VLAN", "SERVICE_VLAN_L1_TN"]
    assert "*..4]" in c1
    assert q.clamp_hops("999") == 30
    assert q.clamp_hops(0) == 1
    assert q.clamp_hops("x") == 12
    assert q.clamp_hops("3; DETACH DELETE n") == 12  # not an integer: default, never in the text


def test_values_that_are_null_empty_or_in_another_shape_are_tolerated() -> None:
    assert q.text(None) is None
    assert q.text("  ") is None
    assert q.text(" x ") == "x"
    assert q.as_list(None) == []
    assert q.as_list("RADIO") == ["RADIO"]
    assert q.as_list("RADIO, FO") == ["RADIO", "FO"]
    assert q.as_list(["A", None, ""]) == ["A"]
    assert q.lag_class("MAIN") == "main"
    assert q.lag_class("Master") == "master"
    assert q.lag_class("") is None
    assert q.lag_class(None) is None
    host = q._host({"name": "h", "brand": "huawei", "model": "", "tech": None})
    assert host is not None
    assert host["brand"] == "HUAWEI"
    assert host["model"] is None
    assert host["family"] == "other"
    assert q._host(None) is None


def test_links_are_classified_physical_or_logical_from_the_configurable_values() -> None:
    s = sch.Schema.from_map(None)
    assert q.link_class(["RADIO"], s) == "physical"
    assert q.link_class(["fo"], s) == "physical"
    assert q.link_class(["SERVICE_VLAN"], s) == "logical"
    assert q.link_class(["SERVICE_VLAN_L1_TN"], s) == "logical"
    assert q.link_class(["FO", "SERVICE_VLAN"], s) == "physical"  # a physical type wins
    assert q.link_class([], s) == "unknown"
    other = sch.Schema.from_map({"values": {"physical_link_types": ["MW"]}})
    assert q.link_class(["MW"], other) == "physical"
    assert q.link_class(["RADIO"], other) == "unknown"


def test_the_technology_says_what_a_host_is() -> None:
    assert q.tech_family("MMOO", None) == "microwave"
    assert q.tech_family("MMOO_BE", None) == "microwave"  # E band
    assert q.tech_family("FO", "ATN") == "fibre"
    assert q.tech_family(None, "Baseband") == "other"


async def test_a_radio_link_relation_counts_as_radio_and_takes_the_host_tech() -> None:
    s = sch.Schema.from_map(None)
    row = {
        "id": "4:x:1", "rel": "RadioLink", "outgoing": False, "host": "a",
        "other": {"name": "b", "nemo": "N2", "tech": "MMOO", "brand": "AVIAT"},
        "other_site": "N2", "r": {},
    }  # fmt: skip
    rec = Recorder([row])
    (link,) = await q.links_of_host(rec, s, "a")  # type: ignore[arg-type]
    assert link["link_types"] == ["RADIO"]
    assert link["techs"] == ["MMOO"]
    assert link["kind"] == "physical"
    assert link["remote_site"] == "N2"


# --- the sections render hostile and incomplete data safely ---------------------------------


def _env() -> Any:
    from ztnms.core.modules import load_modules
    from ztnms.web.app import build_templates

    return build_templates(load_modules(["about", "datasources"])).env


class _Src:
    name = "lab <b>x</b>"
    type = "neo4j"


def test_graph_text_is_escaped_and_nulls_do_not_break_the_sections() -> None:
    from ztnms.modules.datasources.cache import Answer

    evil = "<script>alert(1)</script>"
    host = {"name": evil, "brand": None, "model": None, "tech": None, "kind": None,
            "ip": None, "ip_mgmt": None, "is_agg": False, "family": "other"}  # fmt: skip
    link = {"id": "1", "local": evil, "remote": None, "remote_site": None, "outgoing": True,
            "techs": [], "link_types": [], "local_ports": [], "remote_ports": [],
            "line_count": None, "kind": "unknown", "remote_host": {}}  # fmt: skip
    pop = Answer("stale", {"found": True, "site": {"name": evil, "region": None, "comuna": None,
                 "status": None}, "hosts": [host], "links": [link]}, 4000, "sin respuesta: x",
                 "snapshot")  # fmt: skip
    html = _env().get_template("datasources/_pop.html").render(
        nemo="X1", views=[{"source": _Src(), "pop": pop, "path": None}], notice=None,
        to="", hops=12, logical=False, can_manage=False, tech_label=q.tech_label,
    )  # fmt: skip
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "la fuente no responde" in html
    assert "snapshot" in html
    assert "hace 1 h" in html
    node = Answer("live", {"found": True, "match": "ip", "host": host, "links": [link],
                           "radios": [], "services": [{"uid": evil, "transport": None, "agg": None,
                           "route": [{"kind": "port", "ref": None, "host": None, "route_id": None,
                                      "hop": None, "roles": [], "source": None}]}]}, 0)  # fmt: skip

    class _Node:
        mgmt_ip = "198.18.0.1"

    html = _env().get_template("datasources/_node.html").render(
        node=_Node(), views=[{"source": _Src(), "node": node}], notice=None, can_manage=False,
        tech_label=q.tech_label,
    )  # fmt: skip
    assert "<script>" not in html
    assert "<b>x</b>" not in html


def test_the_password_only_goes_to_the_address_it_was_saved_with() -> None:
    from types import SimpleNamespace

    from ztnms.core.crypto import SecretBox
    from ztnms.modules.datasources import service

    box = SecretBox(Fernet.generate_key().decode())
    source = SimpleNamespace(
        uri="bolt://a.example:7687", secret_enc=service._seal(box, "bolt://a.example:7687", "pw")
    )
    assert service.decrypt_secret(box, source) == "pw"  # type: ignore[arg-type]
    source.uri = "bolt://other.example:7687"  # changed by any path other than the form
    assert service.decrypt_secret(box, source) is None  # type: ignore[arg-type]
    legacy = SimpleNamespace(uri="bolt://a.example:7687", secret_enc=box.encrypt("pw"))
    assert service.decrypt_secret(box, legacy) is None  # type: ignore[arg-type]


def test_an_older_password_cannot_pass_for_a_bound_one() -> None:
    import json
    from types import SimpleNamespace

    from ztnms.core.crypto import SecretBox
    from ztnms.modules.datasources import service

    box = SecretBox(Fernet.generate_key().decode())
    uri = "bolt://10.0.0.5:7687"
    # an older password shaped like the new format, with the current address inside
    forged = service._BOUND + json.dumps({"u": uri, "s": "x", "t": "0" * 64})
    old = SimpleNamespace(uri=uri, secret_enc=box.encrypt(forged))
    assert service.decrypt_secret(box, old) is None  # type: ignore[arg-type]
    assert not service.secret_is_bound(box, old)  # type: ignore[arg-type]
    # a multi-line older password that merely contains the address
    multi = SimpleNamespace(uri=uri, secret_enc=box.encrypt(f"{service._BOUND}\n{uri}\nclave"))
    assert service.decrypt_secret(box, multi) is None  # type: ignore[arg-type]
    # another installation's key cannot have tagged it
    other = SecretBox(Fernet.generate_key().decode())
    alien = SimpleNamespace(
        uri=uri, secret_enc=box.encrypt(other.decrypt(service._seal(other, uri, "pw")))
    )
    assert service.decrypt_secret(box, alien) is None  # type: ignore[arg-type]


async def test_a_source_with_an_unbound_password_reports_it_instead_of_failing() -> None:
    from types import SimpleNamespace

    from ztnms.modules.datasources import neo4j_type

    source = SimpleNamespace(
        uri="bolt://10.0.0.5:7687", username="u", secret_enc=b"x", schema_map={}
    )
    outcome = await neo4j_type.test(source, None)  # type: ignore[arg-type]
    assert not outcome.ok
    assert "vuelva a escribirla" in (outcome.error or "")


def test_an_unreadable_password_is_reported_never_raised() -> None:
    import json
    from types import SimpleNamespace

    from ztnms.core.crypto import SecretBox
    from ztnms.modules.datasources import service

    box = SecretBox(Fernet.generate_key().decode())
    uri = "bolt://10.0.0.5:7687"
    other = SecretBox(Fernet.generate_key().decode())
    cases = {
        "another key": other.encrypt("pw"),
        "damaged token": b"gAAAAA-not-a-token",
        "non-ascii tag": box.encrypt(service._BOUND + json.dumps({"u": uri, "s": "x", "t": "é"})),
        "lone surrogate": box.encrypt(
            service._BOUND + '{"u": "' + uri + '", "s": "\\ud800", "t": "00"}'
        ),
        "not json": box.encrypt(service._BOUND + "{nope"),
        "wrong types": box.encrypt(service._BOUND + json.dumps({"u": 1, "s": 2, "t": 3})),
    }
    for name, token in cases.items():
        src = SimpleNamespace(uri=uri, secret_enc=token)
        assert service.decrypt_secret(box, src) is None, name  # type: ignore[arg-type]
        assert not service.secret_is_bound(box, src), name  # type: ignore[arg-type]
