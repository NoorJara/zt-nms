"""M8 extra (ADR-041): links inferred from interface descriptions for nodes without LLDP.

Synthetic data only (198.18.81.0/24).
"""

from sqlalchemy import delete, select, text

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import LldpNeighbor, Node, NodeComponent, Site, TopologyLink
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.topology import descriptors, graph

MODULES = load_modules(["about", "snmp", "discovery", "cli", "topology", "validators"])


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.like("TD%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.like("TD%")))
            await db.commit()
    finally:
        await engine.dispose()


async def _node(db, site: Site, ip: str, name: str, ifs: dict[str, dict]) -> Node:  # type: ignore[no-untyped-def,type-arg]
    node = await inv.create_node(
        db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.OTHER, snmp_credential_id=None
    )
    node.sys_name = name
    for key, attrs in ifs.items():
        db.add(
            NodeComponent(node_id=node.id, kind="interface", key=key, attrs={"type": 6, **attrs})
        )
    await db.flush()
    return node


async def _seed(settings: Settings) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = {}
            for code in ("TD1", "TD2", "TD3"):
                s = await inv.save_site(db, site=None, name=f"td {code}")
                await pops.apply_fields(db, s, nemonico=code)
                sites[code] = s
            a = await _node(
                db, sites["TD1"], "198.18.81.1", "td-a",
                {
                    "Gi0/0/1": {"alias": "UPLINK a TD2"},
                    "Gi0/0/2": {"alias": "entre TD2 y TD3"},  # ambiguous
                    "Gi0/0/3": {"alias": "local TD1"},  # own POP
                    "Gi0/0/4": {"alias": "", "descr": "td3-core"},  # descr only, POP with 2 nodes
                    "Gi0/0/5": {"alias": "ZZZ999 cliente"},  # not a known POP
                    "Lo0": {"alias": "TD2", "type": 24},
                    "Gi0/0/6": {"alias": "<img src=x onerror=alert(1)> TD2"},
                },
            )  # fmt: skip
            b = await _node(
                db, sites["TD2"], "198.18.81.2", "td-b", {"Gi0/1/1": {"alias": "to TD1"}}
            )
            c1 = await _node(db, sites["TD3"], "198.18.81.3", "td-c1", {})
            c2 = await _node(db, sites["TD3"], "198.18.81.4", "td-c2", {})
            await db.commit()
            return {"a": a.id, "b": b.id, "c1": c1.id, "c2": c2.id}
    finally:
        await engine.dispose()


async def _rebuild(settings: Settings, **kw) -> dict[str, int]:  # type: ignore[no-untyped-def]
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            stats = await descriptors.rebuild(db, settings, **kw)
            await db.commit()
            return stats
    finally:
        await engine.dispose()


async def _links(settings: Settings) -> list[tuple[int, str, str, float, int | None]]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = (
                await db.execute(
                    select(TopologyLink)
                    .join(Node, Node.id == TopologyLink.node_id)
                    .where(text("host(node.mgmt_ip) LIKE '198.18.81.%'"))
                    .order_by(TopologyLink.node_id, TopologyLink.local_if)
                )
            ).scalars()
            return [
                (r.node_id, r.local_if, r.matched, r.confidence, r.remote_node_id) for r in rows
            ]
    finally:
        await engine.dispose()


def test_descriptor_links_lifecycle(settings: Settings) -> None:
    run(_wipe(settings))
    ids = run(_seed(settings))
    try:
        stats = run(_rebuild(settings))
        assert stats["ambiguous"] >= 1
        links = run(_links(settings))
        a, b = ids["a"], ids["b"]
        by_if = {(n, i): (m, c, r) for n, i, m, c, r in links}
        assert by_if[(a, "Gi0/0/1")] == ("TD2", 0.5, b)  # alias; TD2 has one node: the far end
        assert by_if[(a, "Gi0/0/4")] == ("TD3", 0.3, None)  # descr; TD3 has two nodes: to the POP
        assert by_if[(b, "Gi0/1/1")] == ("TD1", 0.5, a)
        assert (a, "Gi0/0/2") not in by_if  # ambiguous
        assert (a, "Gi0/0/3") not in by_if  # own POP
        assert (a, "Gi0/0/5") not in by_if  # unknown token
        assert (a, "Lo0") not in by_if  # loopback
        assert all(c < 1.0 for _n, _i, _m, c, _r in links)
        # idempotent
        run(_rebuild(settings))
        assert len(run(_links(settings))) == len(links)
        # the text changes: the link follows it
        run(_set_alias(settings, a, "Gi0/0/1", "uplink a TD3"))
        run(_rebuild(settings))
        moved = {(n, i): m for n, i, m, _c, _r in run(_links(settings))}
        assert moved[(a, "Gi0/0/1")] == "TD3"
        run(_set_alias(settings, a, "Gi0/0/1", "sin destino"))
        run(_rebuild(settings))
        assert (a, "Gi0/0/1") not in {(n, i) for n, i, *_ in run(_links(settings))}
        run(_set_alias(settings, a, "Gi0/0/1", "UPLINK a TD2"))
        run(_rebuild(settings))

        # the graph shows them as inferred links, below LLDP, and they can be hidden
        g = run(_graph(settings, hide=False))
        inferred = [e["data"] for e in g["elements"]["edges"] if e["data"]["kind"] == "descriptor"]
        assert inferred
        assert all(0 < e["confidence"] < 1 and e["state"] == "inferred" for e in inferred)
        assert any(n["data"]["status"] == "pop" for n in g["elements"]["nodes"])  # POP with 2 nodes
        assert not [e for e in run(_graph(settings, hide=True))["elements"]["edges"]
                    if e["data"]["kind"] == "descriptor"]  # fmt: skip

        # LLDP wins: a node with an active LLDP neighbour keeps no inferred links
        run(_add_lldp(settings, a, b))
        run(_rebuild(settings))
        remaining = {(n, i) for n, i, *_ in run(_links(settings))}
        assert not [k for k in remaining if k[0] == a]
        assert not [k for k in remaining if k[0] == b]  # b is the far end of an LLDP adjacency
        g2 = run(_graph(settings, hide=False))
        pair = {e["data"]["kind"] for e in g2["elements"]["edges"]
                if {e["data"]["source"], e["data"]["target"]} == {f"n{a}", f"n{b}"}}  # fmt: skip
        assert pair == {"lldp"}
    finally:
        run(_wipe(settings))


def test_descriptor_panel_escapes_text_and_a_custom_pattern_is_honoured(settings: Settings) -> None:
    run(_wipe(settings))
    ids = run(_seed(settings))
    viewer = make_user(settings, UserRole.VIEWER, tag="dlvw")
    try:
        run(_rebuild(settings))
        with client_for(settings, MODULES) as c:
            login(c, viewer)
            g = c.get("/api/v1/topology/graph", params={"isolated": "1"}).json()
            edge = next(
                e["data"]
                for e in g["elements"]["edges"]
                if e["data"]["kind"] == "descriptor" and e["data"]["source"] == f"n{ids['a']}"
            )
            panel = c.get(f"/m/topology/panel/descriptor/{edge['link_id']}")
            assert panel.status_code == 200
            assert "INFERIDO" in panel.text
            assert "confianza" in panel.text
            html_edge = next(
                e["data"]
                for e in g["elements"]["edges"]
                if e["data"]["kind"] == "descriptor" and "<img" in e["data"]["evidence"]
            )
            risky = c.get(f"/m/topology/panel/descriptor/{html_edge['link_id']}").text
            assert "<img src=x" not in risky
            assert "&lt;img" in risky  # device text is never HTML
            assert c.get("/m/topology/panel/descriptor/99999999").status_code == 404
        # a different convention: only "POP-<code>" counts
        custom = settings.model_copy(update={"descriptor_pattern": r"POP-([A-Za-z0-9]+)"})
        run(_set_alias(custom, ids["a"], "Gi0/0/1", "uplink POP-td2"))
        run(_rebuild(custom))
        found = {(n, i) for n, i, *_ in run(_links(custom))}
        assert (ids["a"], "Gi0/0/1") in found
        assert (ids["a"], "Gi0/0/4") not in found  # "td3-core" no longer matches the pattern
    finally:
        cleanup(settings)
        run(_wipe(settings))


async def _set_alias(settings: Settings, node_id: int, ifname: str, alias: str) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            comp = (
                await db.execute(
                    select(NodeComponent).where(
                        NodeComponent.node_id == node_id, NodeComponent.key == ifname
                    )
                )
            ).scalar_one()
            comp.attrs = {**comp.attrs, "alias": alias}
            await db.commit()
    finally:
        await engine.dispose()


async def _add_lldp(settings: Settings, a: int, b: int) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            db.add(
                LldpNeighbor(
                    node_id=a,
                    local_if="Gi0/0/1",
                    remote_chassis_id="02:00:00:00:81:02",
                    remote_port_id="Gi0/1/1",
                    remote_if="Gi0/1/1",
                    remote_node_id=b,
                    state="active",
                )
            )
            await db.commit()
    finally:
        await engine.dispose()


async def _graph(settings: Settings, *, hide: bool) -> dict:  # type: ignore[type-arg]
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return await graph.build_graph(db, graph.Filters(isolated=True, hide_inferred=hide))
    finally:
        await engine.dispose()
