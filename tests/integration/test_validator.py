"""M5/E3: the site/node validator joins LLDP (CLI) neighbourhoods with live SNMP readings of
BOTH ends of each link. The live reader is replaced by a fake with exact values; the plan,
matching and judgement are the real code."""

import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_session_factory
from ztnms.core.models import CatalogItem, LldpNeighbor, Node, NodeComponent, Site
from ztnms.modules.validators import service
from ztnms.modules.validators.limits import load_limits

SITE = "tv-ZZ904"
OTHER = "tv-SANT"
IF_OPER = "1.3.6.1.2.1.2.2.1.8."
IF_ADMIN = "1.3.6.1.2.1.2.2.1.7."
IF_ERR = "1.3.6.1.2.1.2.2.1.14."
RX = "1.3.6.1.4.1.9999.1."  # fake optics OIDs
TX = "1.3.6.1.4.1.9999.2."
CPU = "1.3.6.1.4.1.9999.3.1"


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            sites = select(Site.id).where(Site.name.like("tv-%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name.like("tv-%")))
            await db.execute(text("DELETE FROM snmp_credential WHERE name LIKE 'tv-%'"))
            await db.commit()

    await clean()
    yield f
    await clean()


async def _node(
    db: AsyncSession, site: Site, name: str, ip: str, ifaces: list[str], with_cpu: bool = True
) -> tuple[Node, dict[str, int]]:
    node = await inv.create_node(
        db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.PE, snmp_credential_id=None
    )
    node.sys_name = name
    node.vendor = "Huawei"
    comps: dict[str, int] = {}
    for i, ifname in enumerate(ifaces, 1):
        ifc = NodeComponent(
            node_id=node.id, kind="interface", key=ifname, snmp_index=str(i), attrs={}
        )
        optic = NodeComponent(node_id=node.id, kind="optic", key=f"{ifname} transceiver", attrs={})
        db.add_all([ifc, optic])
        await db.flush()
        comps[ifname] = i
        for metric, oid, comp, attrs in (
            ("if.oper_status", IF_OPER + str(i), ifc.id, {}),
            ("if.in_errors", IF_ERR + str(i), ifc.id, {}),
            ("optic.rx_power", RX + str(i), optic.id, {"scale": 0.01}),
            ("optic.tx_power", TX + str(i), optic.id, {"scale": 0.01}),
        ):
            db.add(
                CatalogItem(
                    node_id=node.id, component_id=comp, category="x", metric_key=metric,
                    instance=f"{ifname}", oid=oid, value_type="gauge", suggested_interval_s=300,
                    attrs=attrs,
                )
            )  # fmt: skip
    if with_cpu:
        db.add(
            CatalogItem(
                node_id=node.id, category="base", metric_key="cpu.usage", instance="1", oid=CPU,
                value_type="gauge", suggested_interval_s=300, attrs={},
            )
        )  # fmt: skip
    await db.flush()
    return node, comps


def _link(a: Node, a_if: str, b: Node | None, b_if: str, name: str) -> LldpNeighbor:
    return LldpNeighbor(
        node_id=a.id, local_if=a_if, remote_chassis_id=f"aa:{name}", remote_port_id=b_if,
        remote_if=b_if, remote_sys_name=name, remote_node_id=b.id if b else None,
    )  # fmt: skip


def fake_reader(
    readings: dict[str, dict[str, int | None]], second: dict[str, dict[str, int]] | None = None
):  # type: ignore[no-untyped-def]
    async def read(job: service.ReadJob) -> service.NodeLive:
        values = readings.get(str(job.node.mgmt_ip))
        if values is None:
            return service.NodeLive(False, "tiempo de espera agotado")
        sec = (second or {}).get(str(job.node.mgmt_ip), {})
        return service.NodeLive(True, first=dict(values), second=dict(sec))

    return read


def values(
    comps: dict[str, int], *, oper: int = 1, admin: int = 1, rx: float, tx: float, cpu: int = 30
) -> dict[str, int | None]:
    out: dict[str, int | None] = {CPU: cpu}
    for _name, i in comps.items():
        out[IF_OPER + str(i)] = oper
        out[IF_ADMIN + str(i)] = admin
        out[IF_ERR + str(i)] = 0
        out[RX + str(i)] = round(rx * 100)
        out[TX + str(i)] = round(tx * 100)
    return out


async def test_site_tree_both_ends_degraded_link_and_unknown_neighbour(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        site = await inv.save_site(db, site=None, name=SITE)
        other = await inv.save_site(db, site=None, name=OTHER)
        atn, a = await _node(
            db, site, "ATN-ZZ904", "172.31.10.211", ["GE0/0/1", "GE0/0/2", "GE0/0/3"]
        )
        pe, p = await _node(db, other, "PE-SANT01", "172.31.10.212", ["GE1/0/3"])
        atn3, c = await _node(db, site, "ATN-ZZ905", "172.31.10.213", ["GE0/0/1"])
        db.add_all(
            [
                _link(atn, "GE0/0/1", pe, "GigabitEthernet1/0/3", "PE-SANT01"),
                _link(atn, "GE0/0/2", atn3, "GigabitEthernet0/0/1", "ATN-ZZ905"),
                _link(atn, "GE0/0/3", None, "Ethernet1/1", "unknown-ext"),
                _link(atn3, "GE0/0/1", atn, "GE0/0/2", "ATN-ZZ904"),
            ]
        )
        await db.commit()
    readings = {
        "172.31.10.211": {
            **values(a, rx=-8.1, tx=-2.3, cpu=34),
            RX + "2": -2240,
            TX + "2": -310,
            IF_OPER + "3": 1,
        },
        "172.31.10.212": values(p, rx=-7.9, tx=-2.0),
        "172.31.10.213": {**values(c, rx=-21.8, tx=-3.0), CPU: 20},
    }
    async with fac() as db:
        result = await service.validate_site(
            db, settings, "tv-zz904", reader=fake_reader(readings), limits=load_limits()
        )
    assert result["status"] == "WARNING"
    atn_v = next(n for n in result["nodes"] if n["name"] == "ATN-ZZ904")
    assert atn_v["status"] == "WARNING"
    assert atn_v["cpu_percent"] == 34.0
    by_if = {lk["local"]["interface"]: lk for lk in atn_v["links"]}

    ok = by_if["GE0/0/1"]
    assert ok["level"] == "OK"
    assert ok["remote"]["node"] == "PE-SANT01"  # a node of ANOTHER site is read for its end
    assert ok["remote"]["rx_dbm"] == -7.9
    assert ok["local"]["tx_dbm"] == -2.3
    assert (ok["local"]["oper"], ok["remote"]["oper"]) == ("up", "up")

    bad = by_if["GE0/0/2"]
    assert bad["level"] == "DEGRADADO"
    assert bad["local"]["rx_dbm"] == -22.4
    assert bad["remote"]["rx_dbm"] == -21.8  # the far end of the P2P is read too
    assert bad["remote"]["rx_level"] == "DEGRADADO"

    unknown = by_if["GE0/0/3"]
    assert unknown["remote"]["monitored"] is False
    assert unknown["remote"]["level"] == "SIN DATOS"
    assert unknown["level"] != "DOWN"  # an unknown neighbour never invents a failure


async def test_down_interface_unreachable_node_and_errors_that_grow(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        site = await inv.save_site(db, site=None, name=SITE)
        a, ac = await _node(db, site, "A", "172.31.10.221", ["GE0/0/1", "GE0/0/2"])
        b, bc = await _node(db, site, "B", "172.31.10.222", ["GE0/0/1", "GE0/0/2"])
        c, _cc = await _node(db, site, "C", "172.31.10.223", ["GE0/0/1"])
        db.add_all(
            [
                _link(a, "GE0/0/1", b, "GE0/0/1", "B"),
                _link(a, "GE0/0/2", b, "GE0/0/2", "B"),
                _link(c, "GE0/0/1", a, "GE0/0/1", "A"),
            ]
        )
        await db.commit()
    readings = {
        "172.31.10.221": {**values(ac, rx=-5, tx=-3), IF_OPER + "1": 2},  # A GE0/0/1 oper down
        "172.31.10.222": values(bc, rx=-5, tx=-3),
        # C does not answer
    }
    second = {"172.31.10.221": {IF_ERR + "2": 7}}  # errors on A GE0/0/2 grew during the sample
    async with fac() as db:
        result = await service.validate_node(
            db, settings, a.id, reader=fake_reader(readings, second), limits=load_limits()
        )
    node = result["nodes"][0]
    by_if = {lk["local"]["interface"]: lk for lk in node["links"]}
    assert by_if["GE0/0/1"]["level"] == "DOWN"
    assert "estado operativo down" in by_if["GE0/0/1"]["local"]["notes"][0]
    assert by_if["GE0/0/2"]["level"] == "DEGRADADO"
    assert by_if["GE0/0/2"]["local"]["errors_growing"] is True
    assert result["status"] == "WARNING"

    async with fac() as db:
        site_result = await service.validate_site(
            db, settings, SITE, reader=fake_reader(readings, second), limits=load_limits()
        )
    c_view = next(n for n in site_result["nodes"] if n["name"] == "C")
    assert c_view["status"] == "DOWN"
    assert c_view["reachable"] is False
    assert site_result["status"] == "WARNING"  # one node down is not the whole site down


async def test_unknown_scope_is_a_clear_error(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        with pytest.raises(service.ValidationError):
            await service.validate_site(db, settings, "no-such-site")
        with pytest.raises(service.ValidationError):
            await service.validate_node(db, settings, 987654)


def test_thresholds_are_data_and_device_limits_win() -> None:
    from ztnms.modules.validators import evaluate as ev

    limits = load_limits()
    assert ev.classify_power(-8.1, limits.optical_power.rx) is ev.Level.OK
    assert ev.classify_power(-22.4, limits.optical_power.rx) is ev.Level.DEGRADED
    assert ev.classify_power(-40.0, limits.optical_power.rx) is ev.Level.DOWN
    assert ev.classify_power(None, limits.optical_power.rx) is ev.Level.UNKNOWN
    own: dict[str, Any] = {
        "alarm_low": -25.0,
        "warn_low": -23.0,
        "warn_high": 0.0,
        "alarm_high": 2.0,
    }
    wide = ev.effective_limits(limits.optical_power.rx, own)
    assert ev.classify_power(-22.4, wide) is ev.Level.OK  # this transceiver tolerates it
    broken = {"alarm_low": 0.0, "warn_low": -23.0, "warn_high": 0.0, "alarm_high": 2.0}
    assert ev.effective_limits(limits.optical_power.rx, broken) == limits.optical_power.rx


async def test_real_snmp_reading_of_two_lab_nodes_over_an_lldp_link(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """End to end with the real reader: two snmpsim nodes are identified and discovered by the
    pipeline, an LLDP neighbourhood (as the CLI would have stored it) joins them, and the validator
    reads both live."""
    from ztnms.core import pipeline
    from ztnms.core.crypto import SecretBox
    from ztnms.core.modules import load_modules

    stages = load_modules(["snmp", "discovery"]).pipeline_stages
    box = SecretBox(settings.secret_key)
    async with fac() as db:
        site = await inv.save_site(db, site=None, name=SITE)
        ids = []
        for ip, community in (
            ("172.31.10.22", "zt-huawei"),
            ("172.31.10.11", "zt-huawei"),
        ):
            cred = await inv.save_credential(
                db, box, credential=None, name=f"tv-{ip}", version=inv.SnmpVersion.V2C,
                community=community,
            )  # fmt: skip
            node = await inv.create_node(
                db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.PE, snmp_credential_id=cred.id
            )
            await pipeline.enqueue(db, node.id, stages)
            ids.append(node.id)
        await db.commit()
    await pipeline.Scheduler(fac, settings, stages).drain()
    async with fac() as db:
        a, b = await db.get(Node, ids[0]), await db.get(Node, ids[1])
        assert a is not None
        assert b is not None
        if_a = (
            await db.execute(
                select(NodeComponent)
                .where(NodeComponent.node_id == a.id, NodeComponent.kind == "interface")
                .limit(1)
            )
        ).scalar_one()
        if_b = (
            await db.execute(
                select(NodeComponent)
                .where(NodeComponent.node_id == b.id, NodeComponent.kind == "interface")
                .limit(1)
            )
        ).scalar_one()
        db.add(_link(a, if_a.key, b, if_b.key, b.sys_name or "ne8000"))
        await db.commit()
    async with fac() as db:
        result = await service.validate_site(db, settings, SITE)
    nodes = {n["id"]: n for n in result["nodes"]}
    assert all(n["reachable"] for n in nodes.values()), [n["error"] for n in nodes.values()]
    link = nodes[ids[0]]["links"][0]
    assert link["local"]["oper"] is not None  # read live over SNMP
    assert link["remote"]["oper"] is not None  # and the far end too
    assert link["local"]["interface"] == if_a.key


def test_validate_api_and_page(settings: Settings) -> None:
    from tests.integration.webtools import cleanup, client_for, login, make_user, run
    from ztnms.core.modules import load_modules
    from ztnms.core.roles import UserRole

    modules = load_modules(["about", "snmp", "discovery", "cli", "topology", "validators"])
    viewer = make_user(settings, UserRole.VIEWER, tag="valview")
    operator = make_user(settings, UserRole.OPERATOR, tag="valop")

    async def setup() -> None:
        from ztnms.core.db import create_engine

        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                site = await inv.save_site(db, site=None, name="tv-API")
                await _node(db, site, "api-node", "172.31.10.231", ["GE0/0/1"])
                # two nodes with the same sysName: the "which one?" list must still lead to a result
                await _node(db, site, "dup-name", "172.31.10.232", ["GE0/0/1"])
                await _node(db, site, "dup-name", "172.31.10.233", ["GE0/0/1"])
                await db.commit()
        finally:
            await engine.dispose()

    run(setup())
    try:
        with client_for(settings, modules) as client:
            assert client.get("/api/v1/validate/site/tv-API").status_code in (401, 303)
            # A9-01: a validation reads the devices live with the inventory credentials: operator
            login(client, viewer)
            assert client.get("/api/v1/validate/site/tv-api").status_code == 403
            assert client.get("/m/validators/result", params={"q": "tv-API"}).status_code == 403
            client.cookies.clear()
            login(client, operator)
            ok = client.get("/api/v1/validate/site/tv-api")  # case-insensitive
            assert ok.status_code == 200
            body = ok.json()
            assert body["scope"] == "site"
            assert body["nodes"][0]["name"] == "api-node"
            assert body["status"] == "SIN MONITOREAR"  # no SNMP credential: nothing was invented
            assert client.get("/api/v1/validate/site/nope").status_code == 404
            assert client.get("/api/v1/validate/node/99999999").status_code == 404
            node_id = body["nodes"][0]["id"]
            assert client.get(f"/api/v1/validate/node/{node_id}").json()["scope"] == "node"
            html = client.get("/m/validators/result", params={"q": "tv-API"})
            assert html.status_code == 200
            assert "POP tv-API" in html.text
            assert "Validador" in client.get("/m/validators/").text
            # partial search -> list; clicking a choice (by id / site) loads the validation
            choices = client.get("/m/validators/result", params={"q": "dup-na"})
            assert "¿Cuál de estos?" in choices.text
            links = re.findall(r'href="(/m/validators/\?node_id=\d+)"', choices.text)
            assert len(links) == 2  # both same-named nodes are offered, each with its own id
            for link in links:
                page = client.get(link)  # the full page the click opens...
                assert page.status_code == 200
                frag = re.search(r'hx-get="([^"]+)" hx-trigger="load"', page.text)
                assert frag is not None  # ...auto-loads exactly that node
                loaded = client.get(frag.group(1).replace("&amp;", "&"))
                assert "NODO dup-name" in loaded.text
                assert "¿Cuál de estos?" not in loaded.text
            site_choices = client.get("/m/validators/result", params={"q": "tv-AP"})
            assert 'href="/m/validators/?site=tv-API"' in site_choices.text
            site_page = client.get("/m/validators/", params={"site": "tv-API"})
            assert 'hx-get="/m/validators/result?site=tv-API"' in site_page.text
            nothing = client.get("/m/validators/result", params={"q": "zzz-nothing"})
            assert "Nada coincide" in nothing.text
            tabs = client.get("/").text
            assert ">Validador<" in tabs
    finally:
        cleanup(settings)

        async def drop() -> None:
            from ztnms.core.db import create_engine

            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    sites = select(Site.id).where(Site.name.like("tv-%"))
                    await db.execute(delete(Node).where(Node.site_id.in_(sites)))
                    await db.execute(delete(Site).where(Site.name.like("tv-%")))
                    await db.commit()
            finally:
                await engine.dispose()

        run(drop())
