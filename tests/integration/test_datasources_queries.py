"""M12 / Part 3 (ADR-045): the queries over the FICTITIOUS lab graph (read-only client)."""

from typing import Any

import pytest

from tests.integration.conftest import LAB_NEO4J_PASSWORD, LAB_NEO4J_USER
from ztnms.modules.datasources import queries as q
from ztnms.modules.datasources.client import GraphClient
from ztnms.modules.datasources.schema import Schema

S = Schema.from_map(None)


async def with_client(uri: str, fn: Any, schema: Schema = S) -> Any:
    c = GraphClient(uri, LAB_NEO4J_USER, LAB_NEO4J_PASSWORD, timeout_s=15)
    try:
        return await fn(c, schema)
    finally:
        await c.close()


async def test_place_by_nemonic_and_the_hosts_of_a_place(lab_neo4j: str) -> None:
    place = await with_client(lab_neo4j, lambda c, s: q.site(c, s, "ZL010"))
    assert place["name"] == "Lugar ficticio 10"
    assert place["lat"] == pytest.approx(-34.115)
    assert await with_client(lab_neo4j, lambda c, s: q.site(c, s, "NOPE")) is None
    hosts = await with_client(lab_neo4j, lambda c, s: q.hosts_of_site(c, s, "ZL010"))
    assert [h["name"] for h in hosts] == ["zl010-er1", "zl010-er2", "zl010-ran1", "zl010-rp1"]
    er = hosts[0]
    assert (er["brand"], er["model"], er["tech"], er["family"]) == (
        "ERICSSON", "MINI-LINK 6352", "MMOO", "microwave",
    )  # fmt: skip
    assert hosts[1]["tech"] == "MMOO_BE"
    assert hosts[2]["kind"] == "RAN P"
    assert hosts[2]["tech"] is None
    assert not any(h["is_agg"] for h in hosts)
    z1 = await with_client(lab_neo4j, lambda c, s: q.hosts_of_site(c, s, "ZL001"))
    assert {h["kind"] for h in z1 if h["is_agg"]} == {"PE-RAN", "R6K"}


async def test_empty_and_null_properties_come_back_as_none_without_error(lab_neo4j: str) -> None:
    hosts = await with_client(lab_neo4j, lambda c, s: q.hosts_of_site(c, s, "ZL015"))
    assert len(hosts) == 3
    by_name = {h["name"]: h for h in hosts}
    x1, x2, x3 = by_name["zl015-x1"], by_name["zl015-x2"], by_name["zl015-x3"]
    assert x1["brand"] is None
    assert x1["model"] is None  # the graph has an empty string
    assert x2["tech"] is None
    assert x2["kind"] is None
    assert x3["brand"] is None
    assert x2["ip"] is None
    assert all(h["family"] == "other" for h in hosts)
    # nothing links them: no neighbours, no radios, no services, and no error
    for h in hosts:
        assert (
            await with_client(lab_neo4j, lambda c, s, n=h["name"]: q.links_of_host(c, s, n)) == []
        )
        assert (
            await with_client(lab_neo4j, lambda c, s, n=h["name"]: q.radios_of_host(c, s, n)) == []
        )
        assert (
            await with_client(lab_neo4j, lambda c, s, n=h["name"]: q.services_of_host(c, s, n))
            == []
        )


async def test_neighbours_walk_topology_links_and_the_radiolink_relation_both_ways(
    lab_neo4j: str,
) -> None:
    mid = await with_client(lab_neo4j, lambda c, s: q.links_of_host(c, s, "zl006-hw1"))
    assert {(ln["remote"], ln["outgoing"]) for ln in mid} == {
        ("zl005-hw1", False),  # the chain arrives from the previous hop...
        ("zl007-hw1", True),  # ...and leaves to the next one
    }
    assert all(ln["kind"] == "physical" for ln in mid)
    # ports follow the host that is asking: local ports are the host's own
    prev = next(ln for ln in mid if ln["remote"] == "zl005-hw1")
    assert (prev["local_ports"], prev["remote_ports"]) == (["IF1/1"], ["IF1/1"])
    nxt = next(ln for ln in mid if ln["remote"] == "zl007-hw1")
    assert (nxt["local_ports"], nxt["remote_ports"]) == (["IF1/2"], ["IF1/1"])
    assert nxt["techs"] == ["MMOO"]
    assert nxt["link_types"] == ["RADIO"]
    assert nxt["source"] == "topology_link_projection"
    # the logical links are returned and marked logical
    z5 = await with_client(lab_neo4j, lambda c, s: q.links_of_host(c, s, "zl005-hw1"))
    logical = [ln for ln in z5 if ln["kind"] == "logical"]
    assert [ln["remote"] for ln in logical] == ["zl008-hw1"]
    assert logical[0]["link_types"] == ["SERVICE_VLAN"]
    # Aviat has no TOPOLOGY_LINK: its neighbours come from the direct RadioLink relation
    av = await with_client(lab_neo4j, lambda c, s: q.links_of_host(c, s, "zl013-av1"))
    assert {(ln["remote"], ln["outgoing"]) for ln in av} == {
        ("zl012-av1", False),
        ("zl014-av1", True),
    }
    assert all(ln["relation"] == "RadioLink" and ln["kind"] == "physical" for ln in av)
    assert all(ln["link_types"] == ["RADIO"] and ln["techs"] == ["MMOO"] for ln in av)
    # the FO host sees the Aviat radio link too, in the direction it points
    atn = await with_client(lab_neo4j, lambda c, s: q.links_of_host(c, s, "zl004-atn1"))
    assert ("zl012-av1", True) in {(ln["remote"], ln["outgoing"]) for ln in atn}


async def test_the_dual_band_link_shows_two_links_between_the_same_places(lab_neo4j: str) -> None:
    links = await with_client(lab_neo4j, lambda c, s: q.links_of_site(c, s, "ZL010"))
    to_011 = [ln for ln in links if ln["remote_site"] == "ZL011"]
    assert sorted(t for ln in to_011 for t in ln["techs"]) == ["MMOO", "MMOO_BE"]
    ids = [ln["id"] for ln in links]
    assert len(ids) == len(set(ids))  # a link is listed once


async def test_a_link_inside_one_place_is_listed_once(lab_neo4j: str) -> None:
    links = await with_client(lab_neo4j, lambda c, s: q.links_of_site(c, s, "ZL001"))
    inside = [ln for ln in links if ln["remote_site"] == "ZL001"]
    assert len(inside) == 1  # agg1 <-> agg2 would appear twice, once from each host
    assert inside[0]["line_count"] == 2


async def test_shortest_path_is_physical_unless_logical_is_asked(lab_neo4j: str) -> None:
    phys = await with_client(
        lab_neo4j, lambda c, s: q.shortest_path(c, s, source="ZL001", target="ZL004", by="site")
    )
    assert phys["found"]
    assert phys["sites"] == ["ZL001", "ZL002", "ZL004"]  # through the FO ring, 2 hops
    assert phys["hops"] == 2
    assert {ln["kind"] for ln in phys["links"]} == {"physical"}
    both = await with_client(
        lab_neo4j,
        lambda c, s: q.shortest_path(
            c, s, source="ZL001", target="ZL004", by="site", include_logical=True
        ),
    )
    assert both["sites"] == ["ZL001", "ZL004"]  # the service VLAN shortcut: 1 hop
    assert both["links"][0]["kind"] == "logical"
    assert both["include_logical"] is True


async def test_shortest_path_crosses_the_three_brands_and_respects_the_hop_cap(
    lab_neo4j: str,
) -> None:
    far = await with_client(
        lab_neo4j, lambda c, s: q.shortest_path(c, s, source="ZL001", target="ZL014", by="site")
    )
    assert far["found"]
    assert far["sites"] == ["ZL001", "ZL002", "ZL004", "ZL012", "ZL013", "ZL014"]
    assert [ln["relation"] for ln in far["links"]][-3:] == ["RadioLink"] * 3  # the Aviat part
    cut = await with_client(
        lab_neo4j,
        lambda c, s: q.shortest_path(c, s, source="ZL001", target="ZL014", by="site", max_hops=3),
    )
    assert not cut["found"]
    assert cut["max_hops"] == 3
    hosts = await with_client(
        lab_neo4j,
        lambda c, s: q.shortest_path(c, s, source="zl009-er1", target="zl011-er1", by="host"),
    )
    assert [h["name"] for h in hosts["hosts"]] == ["zl009-er1", "zl010-er1", "zl011-er1"]
    iso = await with_client(
        lab_neo4j, lambda c, s: q.shortest_path(c, s, source="ZL001", target="ZL015", by="site")
    )
    assert not iso["found"]  # an isolated place: not an error
    assert iso["hosts"] == []


async def test_radios_of_a_host_and_empty_for_a_brand_without_slots(lab_neo4j: str) -> None:
    radios = await with_client(lab_neo4j, lambda c, s: q.radios_of_host(c, s, "zl006-hw1"))
    assert {r["port"] for r in radios} == {"IF1/1", "IF1/2"}
    first = next(r for r in radios if r["port"] == "IF1/1")
    assert first["link_type"] == "RF"
    assert first["radio_model"] == "OptiX RTN 950A ODU"
    assert (first["far_host"], first["far_port"]) == ("zl005-hw1", "IF1/1")  # the other end
    assert await with_client(lab_neo4j, lambda c, s: q.radios_of_host(c, s, "zl012-av1")) == []
    assert await with_client(lab_neo4j, lambda c, s: q.radios_of_host(c, s, "ghost")) == []


async def test_lag_class_is_normalised_when_reading(lab_neo4j: str) -> None:
    for host in ("zl009-er1", "zl005-hw1", "zl012-av1"):
        radios = await with_client(lab_neo4j, lambda c, s, h=host: q.radios_of_host(c, s, h))
        assert all(r["lag_class"] in (None, "master", "slave", "main") for r in radios)
    er = await with_client(lab_neo4j, lambda c, s: q.radios_of_host(c, s, "zl009-er1"))
    assert er  # radio ports are not LAG members
    assert await with_client(
        lab_neo4j,
        lambda c, s: c.read(
            "MATCH (p:Port) WHERE p.lag_class IN ['MAIN', 'Master', 'SLAVE'] RETURN count(p) AS n"
        ),
    )


async def test_services_of_a_host_and_their_route_ordered_by_hop(lab_neo4j: str) -> None:
    svcs = await with_client(lab_neo4j, lambda c, s: q.services_of_host(c, s, "zl010-er1"))
    assert [s["uid"] for s in svcs] == ["svc-005"]
    route = svcs[0]["route"]
    assert [(r["route_id"], r["hop"]) for r in route] == [("r2", 1), ("r2", 2), ("r2", 3)]
    assert route[0]["kind"] == "vlan"
    assert route[1]["roles"] == ["dual_band_extension"]  # a string in the graph, a list for us
    assert route[2]["roles"] == ["logical_path"]
    assert route[1]["host"] == "zl010-er1"
    # an Aviat host reaches its ports through CONNECTED_BY_ALIAS and its services directly
    av = await with_client(lab_neo4j, lambda c, s: q.services_of_host(c, s, "zl012-av1"))
    assert [s["uid"] for s in av] == ["svc-004"]
    assert [(r["kind"], r["hop"]) for r in av[0]["route"]] == [
        ("port", 1),
        ("port", 2),
        ("vlan", 3),
    ]
    assert av[0]["route"][0]["host"] == "zl012-av1"
    assert set(av[0]["route"][2]["roles"]) == {"logical_path", "dual_band_extension"}
    both_roles = await with_client(lab_neo4j, lambda c, s: q.services_of_host(c, s, "zl003-r6k1"))
    assert both_roles[0]["uid"] == "svc-005"


async def test_a_host_is_found_by_management_ip_and_then_by_name(lab_neo4j: str) -> None:
    by_ip = await with_client(lab_neo4j, lambda c, s: q.host_by_ip(c, s, "172.31.10.23"))
    assert by_ip["name"] == "zl011-er1"
    via_mgmt = await with_client(lab_neo4j, lambda c, s: q.host_by_ip(c, s, "198.18.90.5"))
    assert via_mgmt["name"] == "zl002-atn1"  # the aggregator's ip_gestion, not its ip
    assert await with_client(lab_neo4j, lambda c, s: q.host_by_ip(c, s, "203.0.113.9")) is None
    by_name = await with_client(lab_neo4j, lambda c, s: q.host_by_name(c, s, "ZL011-ER1"))
    assert by_name["ip"] == "172.31.10.23"  # case-insensitive
    assert await with_client(lab_neo4j, lambda c, s: q.host_by_name(c, s, "nope")) is None


async def test_another_schema_map_is_configured_not_coded(lab_neo4j: str) -> None:
    # a graph whose site label is other than "Lugar": the map is changed, the code is not
    other_label = Schema.from_map({"labels": {"site": "Site"}})
    assert (
        await with_client(lab_neo4j, lambda c, s: q.site(c, s, "ZL010"), other_label)
    ) is None  # no such label in this graph: the query follows the map
    assert (
        await with_client(lab_neo4j, lambda c, s: q.hosts_of_site(c, s, "ZL010"), other_label) == []
    )
    # another property name: brand read from "modelo" proves the property comes from the map
    remapped = Schema.from_map({"props": {"host": {"brand": "modelo"}}})
    hosts = await with_client(lab_neo4j, lambda c, s: q.hosts_of_site(c, s, "ZL010"), remapped)
    assert hosts[0]["brand"] == "MINI-LINK 6352"
    # a relationship type renamed: no TOPOLOGY_LINK under the new name, so no neighbours
    renamed = Schema.from_map({"rels": {"topology": "OTHER_LINK", "radiolink": "OTHER_RL"}})
    assert (
        await with_client(lab_neo4j, lambda c, s: q.links_of_host(c, s, "zl006-hw1"), renamed) == []
    )


async def test_overview_gives_every_place_with_its_equipment_and_the_links_between_places(
    lab_neo4j: str,
) -> None:
    ov = await with_client(lab_neo4j, lambda c, s: q.overview(c, s))
    places = {p["nemo"]: p for p in ov["places"]}
    assert len(places) == 15
    assert places["ZL010"]["lat"] == pytest.approx(-34.115)
    assert [h["name"] for h in places["ZL010"]["hosts"]][:2] == ["zl010-er1", "zl010-er2"]
    assert places["ZL015"]["hosts"]  # a place with null/empty hosts is still a place
    links = {(g["a"], g["b"], g["kind"], tuple(g["techs"])): g for g in ov["links"]}
    # the dual band: the same two places, two bands, two links
    assert ("ZL010", "ZL011", "physical", ("MMOO",)) in links
    assert ("ZL010", "ZL011", "physical", ("MMOO_BE",)) in links
    assert ("ZL001", "ZL002", "physical", ("FO",)) in links  # the FO ring
    assert ("ZL001", "ZL004", "logical", ("FO",)) in links  # the service-VLAN shortcut
    assert ("ZL004", "ZL012", "physical", ("MMOO",)) in links  # the Aviat hand-off (RadioLink)
    assert ("ZL012", "ZL013", "physical", ("MMOO",)) in links
    # no link starts and ends in one place, and every end is a known place
    assert all(g["a"] != g["b"] and g["a"] in places and g["b"] in places for g in ov["links"])
    assert not [g for g in ov["links"] if "ZL015" in (g["a"], g["b"])]  # isolated
