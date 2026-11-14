"""M11 / 11.3 (ADR-044): links of kind ``transport`` in the topology.

A link inferred from an interface description (ADR-041) is a ``transport`` link when the local
interface carries radio readings (``transport_radio`` catalog items); the graph draws it as its own
layer and the filter can hide it. Synthetic data only (198.18.82.0/24, mnemonics TX*).
"""

from typing import Any

from sqlalchemy import delete, select, text

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, Node, NodeComponent, Site, TopologyLink
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.topology import descriptors, graph

MODULES = load_modules(["about", "snmp", "discovery", "cli", "topology", "validators"])


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.like("TX%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.like("TX%")))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = {}
            for code in ("TX1", "TX2", "TX3"):
                s = await inv.save_site(db, site=None, name=f"tx {code}")
                await pops.apply_fields(db, s, nemonico=code)
                sites[code] = s
            ids: dict[str, int] = {}
            for name, code, ip in (("a", "TX1", "198.18.82.1"), ("b", "TX2", "198.18.82.2"),
                                   ("c", "TX3", "198.18.82.3")):  # fmt: skip
                node = await inv.create_node(
                    db, mgmt_ip=ip, site_id=sites[code].id, role=inv.NodeRole.OTHER,
                    snmp_credential_id=None,
                )  # fmt: skip
                node.sys_name = f"tx-{name}"
                ids[name] = node.id
            # node a: a radio port and an Ethernet port, both naming a neighbouring POP
            for key, alias in (("R1/1", "radio a TX2"), ("Gi0/0/1", "uplink a TX3")):
                db.add(
                    NodeComponent(
                        node_id=ids["a"],
                        kind="interface",
                        key=key,
                        attrs={"type": 6, "alias": alias},
                    )
                )
            db.add(
                CatalogItem(
                    node_id=ids["a"], category="transport_radio", metric_key="radio.rx_power",
                    instance="R1/1", oid="1.3.6.1.4.1.193.81.3.4.3.1.3.1.10.1",
                    value_type="gauge", unit="dBm", suggested_interval_s=300,
                )
            )  # fmt: skip
            await db.commit()
            return ids
    finally:
        await engine.dispose()


async def _rebuild(settings: Settings, ids: list[int]) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await descriptors.rebuild(db, settings, node_ids=ids)
            await db.commit()
    finally:
        await engine.dispose()


async def _kinds(settings: Settings, node: int) -> dict[str, tuple[int, str]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(select(TopologyLink).where(TopologyLink.node_id == node))
            return {r.local_if: (r.id, r.kind) for r in rows.scalars()}
    finally:
        await engine.dispose()


async def _drop_radio_items(settings: Settings, node: int) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(CatalogItem).where(CatalogItem.node_id == node))
            await db.commit()
    finally:
        await engine.dispose()


async def _graph(settings: Settings, **flt: bool) -> dict[str, Any]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return await graph.build_graph(db, graph.Filters(isolated=True, **flt))
    finally:
        await engine.dispose()


def _mine(g: dict[str, Any], node: int) -> dict[str, dict[str, Any]]:
    return {
        e["data"]["source_if"]: e
        for e in g["elements"]["edges"]
        if e["data"]["source"] == f"n{node}" and e["data"]["kind"] != "lldp"
    }


def test_radio_ports_make_transport_links_and_the_filter_hides_them(settings: Settings) -> None:
    run(_wipe(settings))
    ids = run(_seed(settings))
    a = ids["a"]
    try:
        run(_rebuild(settings, list(ids.values())))
        kinds = run(_kinds(settings, a))
        assert kinds["R1/1"][1] == "transport"  # the port has radio readings
        assert kinds["Gi0/0/1"][1] == "descriptor"  # an Ethernet port keeps its kind

        g = run(_graph(settings))
        edges = _mine(g, a)
        radio, eth = edges["R1/1"], edges["Gi0/0/1"]
        assert radio["data"]["kind"] == "transport"
        assert radio["data"]["layer"] == "transport"
        assert "transport" in radio["classes"].split()  # the front end styles edge.transport
        assert eth["data"]["kind"] == "descriptor"
        assert eth["data"]["layer"] == "network"
        assert "transport" not in eth["classes"].split()
        assert radio["data"]["state"] == "inferred"  # state colours are not touched

        hidden = _mine(run(_graph(settings, hide_transport=True)), a)
        assert set(hidden) == {"Gi0/0/1"}  # only the transport layer disappears
        assert not _mine(run(_graph(settings, hide_inferred=True)), a)  # hiding all inferred

        # derived data: the kind follows the node's radio readings (same row, no duplicates)
        before = kinds["R1/1"][0]
        run(_drop_radio_items(settings, a))
        run(_rebuild(settings, list(ids.values())))
        after = run(_kinds(settings, a))
        assert after["R1/1"] == (before, "descriptor")
        run(_rebuild(settings, list(ids.values())))
        assert run(_kinds(settings, a)) == after  # idempotent
    finally:
        run(_wipe(settings))


def test_the_api_filter_and_the_panel_for_a_transport_link(settings: Settings) -> None:
    run(_wipe(settings))
    ids = run(_seed(settings))
    viewer = make_user(settings, UserRole.VIEWER, tag="trvw")
    try:
        run(_rebuild(settings, list(ids.values())))
        with client_for(settings, MODULES) as c:
            login(c, viewer)
            g = c.get("/api/v1/topology/graph", params={"isolated": "1"}).json()
            radio = next(
                e["data"]
                for e in g["elements"]["edges"]
                if e["data"]["kind"] == "transport" and e["data"]["source"] == f"n{ids['a']}"
            )
            off = c.get(
                "/api/v1/topology/graph", params={"isolated": "1", "hide_transport": "1"}
            ).json()
            assert not [e for e in off["elements"]["edges"] if e["data"]["kind"] == "transport"]
            panel = c.get(f"/m/topology/panel/descriptor/{radio['link_id']}")
            assert panel.status_code == 200
            assert "TRANSPORTE" in panel.text
            assert "radio" in panel.text
            page = c.get("/m/topology/").text
            assert 'name="hide_transport"' in page
            assert "Ocultar capa de transporte" in page
            js = c.get("/static/js/topology.js").text
            assert "edge.transport" in js
    finally:
        cleanup(settings)
        run(_wipe(settings))


def test_the_check_constraint_accepts_only_known_kinds(settings: Settings) -> None:
    """Migration 0022: 'transport' is allowed, anything else is still refused by the database."""
    run(_wipe(settings))
    ids = run(_seed(settings))
    try:

        async def attempt(kind: str) -> bool:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    site = (
                        await db.execute(select(Site.id).where(Site.nemonico == "TX2"))
                    ).scalar_one()
                    try:
                        await db.execute(
                            text(
                                "INSERT INTO topology_link (node_id, local_if, kind,"
                                " remote_site_id, source_field, evidence, matched, confidence)"
                                " VALUES (:n, 'X', :k, :s, 'alias', 'e', 'TX2', 0.5)"
                            ),
                            {"n": ids["a"], "k": kind, "s": site},
                        )
                        await db.rollback()
                        return True
                    except Exception:
                        await db.rollback()
                        return False
            finally:
                await engine.dispose()

        assert run(attempt("transport")) is True
        assert run(attempt("descriptor")) is True
        assert run(attempt("microwave")) is False
    finally:
        run(_wipe(settings))
