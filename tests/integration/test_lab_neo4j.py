"""M12 / Part 2 (ADR-045): the FICTITIOUS lab graph reproduces the structure and the observed values
of the external graph, read with the read-only client. Nothing here is real data."""

from typing import Any

import pytest

from tests.integration.conftest import LAB_NEO4J_PASSWORD, LAB_NEO4J_USER
from ztnms.modules.datasources.client import GraphClient, WriteRefusedError, count_labels
from ztnms.modules.datasources.schema import Schema


def client(uri: str) -> GraphClient:
    return GraphClient(uri, LAB_NEO4J_USER, LAB_NEO4J_PASSWORD, timeout_s=15)


async def rows(uri: str, cypher: str, **params: Any) -> list[dict[str, Any]]:
    c = client(uri)
    try:
        return await c.read(cypher, **params)
    finally:
        await c.close()


async def test_health_version_and_counts_per_label(lab_neo4j: str) -> None:
    c = client(lab_neo4j)
    try:
        health = await c.health()
        assert health.ok, health.error
        assert health.version is not None
        assert health.version.startswith(
            "2026.07"
        )  # the image closest to the real server's 2026.07
        counts = await count_labels(c, Schema.from_map(None).labels_to_count())
    finally:
        await c.close()
    assert counts["site"] == 15
    assert counts["host"] == 43
    assert counts["agg"] == 6
    assert counts["service"] == 5


async def test_the_graph_has_the_observed_values(lab_neo4j: str) -> None:
    techs = {r["t"] for r in await rows(lab_neo4j, "MATCH (h:Host) RETURN DISTINCT h.tech AS t")}
    assert {"MMOO", "MMOO_BE", "FO", None, ""} <= techs
    kinds = {
        r["k"]
        for r in await rows(
            lab_neo4j, "MATCH (h:Host:AGG_DEVICE) RETURN DISTINCT h.tipo_equipo AS k"
        )
    }
    assert kinds == {"ATN", "R6K", "PE-RAN"}  # aggregators are FO hosts
    no_agg = {
        r["k"]
        for r in await rows(
            lab_neo4j,
            "MATCH (h:Host) WHERE NOT h:AGG_DEVICE AND h.tipo_equipo <> '' "
            "RETURN DISTINCT h.tipo_equipo AS k",
        )
    }
    assert {"Baseband", "Radio P", "RAN P"} == no_agg
    types = {
        t
        for r in await rows(lab_neo4j, "MATCH ()-[l:TOPOLOGY_LINK]->() RETURN l.link_types AS t")
        for t in r["t"]
    }
    assert types == {"RADIO", "FO", "SERVICE_VLAN", "SERVICE_VLAN_L1_TN"}
    src = {
        r["s"]
        for r in await rows(
            lab_neo4j, "MATCH ()-[l:TOPOLOGY_LINK]->() RETURN DISTINCT l.source AS s"
        )
    }
    assert src == {"topology_link_projection"}
    roles = await rows(lab_neo4j, "MATCH ()-[c:CARRIES_SERVICE]->() RETURN c.route_roles AS r")
    flat = {x for r in roles for x in (r["r"] if isinstance(r["r"], list) else [r["r"]])}
    assert flat == {"logical_path", "dual_band_extension"}
    ptypes = {
        r["t"] for r in await rows(lab_neo4j, "MATCH (p:Port) RETURN DISTINCT p.port_type AS t")
    }
    assert {"LAN", "LAN-DCN", "IF_PORT", "RF", "RF_PORT", None} == ptypes
    lags = {
        r["l"] for r in await rows(lab_neo4j, "MATCH (p:Port) RETURN DISTINCT p.lag_class AS l")
    }
    assert {"master", "slave", "MAIN", "SLAVE", "Master", None} == lags  # mixed case on purpose
    rl = await rows(lab_neo4j, "MATCH (r:RadioLink) RETURN DISTINCT r.type AS t")
    assert [r["t"] for r in rl] == ["RF"]


async def test_each_microwave_brand_has_its_own_structure(lab_neo4j: str) -> None:
    async def n(cypher: str) -> int:
        return int((await rows(lab_neo4j, cypher))[0]["n"])

    for brand in ("HUAWEI", "ERICSSON"):
        slots = await n(
            f"MATCH (h:Host {{marca: '{brand}', tech: 'MMOO'}})-[:HAS_SLOT]->(:Slot) "
            "RETURN count(*) AS n"
        )
        topo = await n(
            f"MATCH (h:Host {{marca: '{brand}', tech: 'MMOO'}})-[:TOPOLOGY_LINK]-() "
            "RETURN count(*) AS n"
        )
        assert slots > 0
        assert topo > 0
    # AVIAT: no Slot, no TOPOLOGY_LINK; direct RadioLink, alias ports and services
    aviat = "MATCH (h:Host {marca: 'AVIAT'})"
    assert await n(f"{aviat}-[:HAS_SLOT]->() RETURN count(*) AS n") == 0
    assert await n(f"{aviat}-[:TOPOLOGY_LINK]-() RETURN count(*) AS n") == 0
    assert await n(f"{aviat}-[:RadioLink]-(:Host) RETURN count(*) AS n") > 0
    assert await n(f"{aviat}-[:CONNECTED_BY_ALIAS]->(:Port) RETURN count(*) AS n") > 0
    assert await n(f"{aviat}-[:HAS_SERVICE]->(:PCS_SERVICE) RETURN count(*) AS n") > 0


async def test_dual_band_link_and_null_hosts_exist(lab_neo4j: str) -> None:
    dual = await rows(
        lab_neo4j,
        "MATCH (a:Host)-[l:TOPOLOGY_LINK]->(b:Host) WHERE a.nemo = 'ZL010' AND b.nemo = 'ZL011' "
        "RETURN l.techs AS t ORDER BY l.techs",
    )
    assert [r["t"] for r in dual] == [["MMOO"], ["MMOO_BE"]]  # the same two sites, two bands
    nulls = await rows(
        lab_neo4j,
        "MATCH (h:Host)-[:LOCATED_IN]->(:Lugar {nemo: 'ZL015'}) "
        "RETURN h.marca AS marca, h.modelo AS modelo, h.tech AS tech ORDER BY h.name",
    )
    assert len(nulls) == 3
    assert any(r["marca"] is None for r in nulls)
    assert any(r["modelo"] == "" for r in nulls)  # empty string, not only null
    assert any(r["tech"] == "" for r in nulls)


async def test_the_lab_hosts_match_zt_nms_lab_nodes(lab_neo4j: str) -> None:
    ips = {r["ip"] for r in await rows(lab_neo4j, "MATCH (h:Host) RETURN h.ip AS ip")}
    assert {"172.31.10.11", "172.31.10.15", "172.31.10.22", "172.31.10.16", "172.31.10.23"} <= ips


async def test_the_client_cannot_write_to_the_lab_graph(lab_neo4j: str) -> None:
    before = (await rows(lab_neo4j, "MATCH (n) RETURN count(n) AS n"))[0]["n"]
    with pytest.raises(WriteRefusedError):
        await rows(lab_neo4j, "CREATE (:Intruso {x: 1})")
    after = (await rows(lab_neo4j, "MATCH (n) RETURN count(n) AS n"))[0]["n"]
    assert before == after


async def test_the_places_are_spread_over_the_map_not_on_a_line(lab_neo4j: str) -> None:
    pts = {
        r["nemo"]: (r["lat"], r["lon"])
        for r in await rows(
            lab_neo4j, "MATCH (s:Lugar) RETURN s.nemo AS nemo, s.latitud AS lat, s.longitud AS lon"
        )
    }
    assert len(pts) == 15
    assert len(set(pts.values())) == 15  # all different
    lats, lons = [p[0] for p in pts.values()], [p[1] for p in pts.values()]
    assert max(lats) - min(lats) > 2.0  # a real spread north-south...
    assert max(lons) - min(lons) > 0.8  # ...and east-west

    # not collinear: some place sits well off the line between the two most distant ones
    (ax, ay), (bx, by) = pts["ZL014"], pts["ZL015"]
    off = max(
        abs((by - ay) * (x - ax) - (bx - ax) * (y - ay))
        / (((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5)
        for x, y in pts.values()
    )
    assert off > 0.3  # degrees away from that line
    assert all(-90 < lat < 0 and -80 < lon < -60 for lat, lon in pts.values())  # inside Chile's box
