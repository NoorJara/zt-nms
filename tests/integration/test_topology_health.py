"""Topology: links coloured by the real state of their ends (operStatus, Rx power).

Synthetic nodes only (198.18.88.0/24). Red (down / no light) > orange (degraded) > green > grey.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    CatalogItem,
    LldpNeighbor,
    MonitoredItem,
    Node,
    NodeComponent,
    Site,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.topology import graph, health

MODULES = load_modules(["about", "snmp", "discovery", "cli", "topology", "validators"])


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.name == "tth-a")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name == "tth-a"))
            await db.commit()
    finally:
        await engine.dispose()


async def _build(
    settings: Settings, scenario: dict[str, Any], keep: bool = False
) -> dict[str, Any]:
    """One link A.Gi1 <-> B.Gi1 (and, optionally, a one-ended link A.Gi2 -> unknown neighbour).

    scenario: oper_a / oper_b (1 up, 2 down), rx_a / rx_b (dBm or None), status (node mon_status),
    ghost_oper (oper of A.Gi2). Returns {"graph": ..., "ids": ...}."""
    engine = create_engine(settings, pool_size=2)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name="tth-a")
            nodes = {}
            for tag, ip in (("a", "198.18.88.1"), ("b", "198.18.88.2")):
                node = await inv.create_node(
                    db,
                    mgmt_ip=ip,
                    site_id=site.id,
                    role=inv.NodeRole.OTHER,
                    snmp_credential_id=None,
                )
                node.sys_name = f"tth-{tag}"
                node.mon_status = scenario.get(f"status_{tag}", scenario.get("status", "up"))
                node.mon_detail = scenario.get(f"detail_{tag}")
                nodes[tag] = node
            await db.flush()
            now = datetime.now(UTC)
            for tag in ("a", "b"):
                ifs = [("Gi1", scenario.get(f"oper_{tag}", 1))]
                if tag == "a":
                    ifs.append(("Gi2", scenario.get("ghost_oper", 1)))
                for name, oper in ifs:
                    attrs = {} if scenario.get("no_ports") else {"oper": oper}
                    db.add(
                        NodeComponent(
                            node_id=nodes[tag].id, kind="interface", key=name, attrs=attrs
                        )
                    )
                rx = scenario.get(f"rx_{tag}")
                if rx is not None:
                    item = CatalogItem(
                        node_id=nodes[tag].id,
                        category="optics",
                        metric_key="optic.rx_power",
                        instance="Gi1",
                        oid="1.3",
                        value_type="gauge",
                        suggested_interval_s=60,
                        attrs={},
                    )
                    db.add(item)
                    await db.flush()
                    db.add(
                        MonitoredItem(
                            catalog_item_id=item.id,
                            interval_s=60,
                            origin="manual",
                            last_value=rx,
                            last_at=now,
                        )
                    )
            if scenario.get("ghost_rx") is not None:  # optic of A.Gi2, the one-ended port
                item = CatalogItem(
                    node_id=nodes["a"].id,
                    category="optics",
                    metric_key="optic.rx_power",
                    instance="Gi2",
                    oid="1.3",
                    value_type="gauge",
                    suggested_interval_s=60,
                    attrs={},
                )
                db.add(item)
                await db.flush()
                db.add(
                    MonitoredItem(
                        catalog_item_id=item.id,
                        interval_s=60,
                        origin="manual",
                        last_value=scenario["ghost_rx"],
                        last_at=now,
                    )
                )
            pairs = (
                (("a", "b", "Gi1"),)
                if scenario.get("oneway")
                else (("a", "b", "Gi1"), ("b", "a", "Gi1"))
            )
            for here, there, port in pairs:
                db.add(
                    LldpNeighbor(
                        node_id=nodes[here].id,
                        local_if=port,
                        remote_chassis_id=f"02:00:00:88:00:0{here}",
                        remote_port_id=port,
                        remote_if=port,
                        remote_node_id=nodes[there].id,
                        state="active",
                    )
                )
            if "ghost_oper" in scenario:
                db.add(
                    LldpNeighbor(
                        node_id=nodes["a"].id,
                        local_if="Gi2",
                        remote_chassis_id="02:00:00:88:ff:ff",
                        remote_port_id="Eth1",
                        remote_if="Eth1",
                        remote_sys_name="fuera-de-zt-nms",
                        remote_node_id=None,
                        state="active",
                    )
                )
            await db.commit()
            g = await graph.build_graph(db, graph.Filters(site="tth-a"), health.Limits())
            return {"graph": g, "ids": {k: v.id for k, v in nodes.items()}}
    finally:
        await engine.dispose()
        if not keep:
            await _wipe(settings)


def _link(g: dict[str, Any], *, ghost: bool = False) -> dict[str, Any]:
    edges = [e for e in g["elements"]["edges"] if e["data"]["kind"] == "lldp"]
    pick = [e for e in edges if e["data"]["target"].startswith("x") == ghost]
    assert len(pick) == 1, edges
    return pick[0]


def check(
    settings: Settings, scenario: dict[str, Any], state: str, status: str, text: str = ""
) -> Any:
    run(_wipe(settings))
    built = run(_build(settings, scenario))
    edge = _link(built["graph"])
    assert edge["data"]["state"] == state, (scenario, edge["data"])
    assert edge["data"]["health"]["status"] == status
    assert state in edge["classes"].split()
    assert text in edge["data"]["tip"], edge["data"]["tip"]
    return built


def test_link_colours_follow_the_state_of_the_ends(settings: Settings) -> None:
    ok = {"rx_a": -8.0, "rx_b": -9.5}
    check(settings, ok, "ok", "OK")
    check(settings, {"oper_b": 2, **ok}, "down", "DOWN", "operStatus down")  # one end down: red
    check(settings, {"oper_a": 2, **ok}, "down", "DOWN", "Gi1")
    check(settings, {"rx_a": -28.0, "rx_b": -9.0}, "degraded", "DEGRADADO", "Rx -28.0 dBm")
    dark = check(settings, {"rx_a": -9.0, "rx_b": -38.2}, "down", "DOWN", "sin luz")  # below -35
    assert "-38.2" in dark["graph"]["elements"]["edges"][0]["data"]["tip"]
    # priority: red beats orange when both happen
    check(settings, {"oper_b": 2, "rx_a": -28.0, "rx_b": -9.0}, "down", "DOWN")
    # no port data and monitored nodes: not claimed green nor red
    check(settings, {"status": "unmonitored"}, "unknown", "SIN DATOS")
    # a node that does not answer SNMP keeps painting its links red, as before
    check(settings, {"status": "down", **ok}, "down", "DOWN", "no responde")


def test_a_warning_node_does_not_paint_a_healthy_link_amber(settings: Settings) -> None:
    ok = {"rx_a": -8.0, "rx_b": -9.0}
    detail = {"detail_b": "una etapa de incorporación falló"}
    # both ends have healthy port data: green, and the tooltip says why a node is in WARNING
    g = check(settings, {"status_b": "warning", **detail, **ok}, "ok", "OK", "ajeno al enlace")
    assert "tth-b" in g["graph"]["elements"]["edges"][0]["data"]["tip"]
    # no port data to judge it: amber, with the reason spelled out
    amber = check(
        settings, {"status_b": "warning", "no_ports": True, **detail}, "warn", "DUDOSO",
        "nodo tth-b en WARNING (una etapa de incorporación falló)",
    )  # fmt: skip
    assert "sin datos de puerto" in amber["graph"]["elements"]["edges"][0]["data"]["tip"]
    # LLDP seen by one end only: amber, and it says so
    check(settings, {"oneway": True, **ok}, "warn", "DUDOSO", "visto por un solo extremo")
    # priority is intact: a degraded link is orange even if a node is in WARNING
    check(settings, {"status_b": "warning", "rx_a": -28.0, "rx_b": -9.0}, "degraded", "DEGRADADO")


def test_one_ended_link_turns_red_when_the_local_port_is_broken(settings: Settings) -> None:
    for scenario, broken in (
        ({"ghost_oper": 1, "rx_a": -8.0, "rx_b": -8.0}, False),
        ({"ghost_oper": 2, "rx_a": -8.0, "rx_b": -8.0}, True),  # local operStatus down
    ):
        run(_wipe(settings))
        built = run(_build(settings, scenario))
        g = built["graph"]
        ghosts = [n for n in g["elements"]["nodes"] if n["data"].get("status") == "external"]
        assert len(ghosts) == 1
        assert ghosts[0]["data"]["broken"] is broken
        assert ("broken" in ghosts[0]["classes"].split()) is broken
        edge = _link(g, ghost=True)
        assert "oneway" in edge["classes"].split()  # still the dotted one-ended line
        if broken:
            assert edge["data"]["state"] == "down"
            assert "down" in edge["classes"].split()
        else:
            assert edge["data"]["state"] != "down"
    # and "no light" on the local Rx of a one-ended link is just as broken
    run(_wipe(settings))
    scenario = {"ghost_oper": 1, "ghost_rx": -40.0, "rx_a": -8.0, "rx_b": -8.0}
    g = run(_build(settings, scenario))["graph"]
    assert [
        n["data"]["broken"] for n in g["elements"]["nodes"] if n["data"].get("status") == "external"
    ] == [True]


def test_panel_states_the_link_clearly(settings: Settings) -> None:
    cases = (
        ({"rx_a": -8.0, "rx_b": -9.0}, "OK"),
        ({"rx_a": -28.0, "rx_b": -9.0}, "DEGRADADO (Rx -28.0 dBm)"),
        ({"oper_b": 2, "rx_a": -8.0}, "DOWN"),
        ({"status": "unmonitored"}, "SIN DATOS"),
        ({"status_b": "warning", "detail_b": "etapa lldp falló", "rx_a": -8.0, "rx_b": -9.0}, "OK"),
        ({"status_b": "warning", "detail_b": "etapa lldp falló", "no_ports": True}, "DUDOSO"),
        ({"oneway": True, "rx_a": -8.0, "rx_b": -9.0}, "DUDOSO"),
    )
    try:
        for n, (scenario, expect) in enumerate(cases):
            run(_wipe(settings))
            run(_build(settings, scenario, keep=True))
            viewer = make_user(settings, UserRole.VIEWER, tag=f"thvw{n}")
            with client_for(settings, MODULES) as c:
                login(c, viewer)
                nb = run(_first_neighbour(settings))
                panel = c.get(f"/m/topology/panel/link/{nb}")
                assert panel.status_code == 200
                assert f">{expect}<" in panel.text, (scenario, panel.text[:400])
                if "detail_b" in scenario:  # the panel gives the same reason as the tooltip
                    assert "nodo tth-b" in panel.text
                    assert "etapa lldp falló" in panel.text
                if scenario.get("oneway"):
                    assert "visto por un solo extremo" in panel.text
                if n == 1:  # the graph API carries the same thing
                    body = c.get("/api/v1/topology/graph", params={"site": "tth-a"}).json()
                    edge = next(e for e in body["elements"]["edges"] if e["data"]["kind"] == "lldp")
                    assert edge["data"]["state"] == "degraded"
                    assert edge["data"]["health"]["headline"] == "DEGRADADO (Rx -28.0 dBm)"
    finally:
        cleanup(settings)
        run(_wipe(settings))


async def _first_neighbour(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            row = (
                await db.execute(
                    select(LldpNeighbor.id)
                    .join(Node, Node.id == LldpNeighbor.node_id)
                    .where(Node.sys_name == "tth-a", LldpNeighbor.local_if == "Gi1")
                )
            ).scalar_one()
            return int(row)
    finally:
        await engine.dispose()
