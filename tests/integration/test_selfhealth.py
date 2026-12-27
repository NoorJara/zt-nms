"""M9: the internal node zt-nms-self and the collector (poller metrics first).

The internal node is NOT a network node: it never shows in node lists, counts, exports,
topology or searches, and nothing ever polls it by SNMP.
"""

import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import dashboard, export, pops, selfnode
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.events import emit
from ztnms.core.models import CatalogItem, MonitoredItem, Node, PollerCycle, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.poller import runner
from ztnms.modules.selfhealth import collector, metrics
from ztnms.modules.topology import graph

MODULES = load_modules(
    ["about", "snmp", "discovery", "cli", "topology", "validators", "selfhealth"]
)


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(Node).where(Node.origin == "internal"))
            await db.execute(delete(Site).where(Site.name == selfnode.SELF_SITE))
            await db.execute(text("DELETE FROM poller_cycle WHERE shard = 'tsh'"))
            # what a collector pass keeps about the collection (ADR-093)
            await db.execute(text("DELETE FROM alert WHERE dedup_key = 'system:poller'"))
            await db.execute(text("DELETE FROM app_setting WHERE key LIKE 'selfhealth.%'"))
            # the backup tests leave a service that stopped beating: not part of these scenarios
            await db.execute(text("DELETE FROM app_setting WHERE key = 'backup.heartbeat'"))
            if not os.environ.get("ZTNMS_TEST_AS_APP"):  # only the owner may empty it
                await db.execute(text("DELETE FROM backup_run"))
            await db.commit()
    finally:
        await engine.dispose()
    await _owner_housekeeping(settings)


async def _owner_housekeeping(settings: Settings) -> None:
    """What only the owner may do, also when the suite runs as the services' role: the policy jobs
    self-health expects to find (a test database may have none) and the removal of expired chunks
    that other tests leave (a clock in 1970, events a year back), which the retention check would
    rightly tell."""
    from tests.integration import conftest as suite
    from ztnms.core import series

    owner = suite.OWNER_SETTINGS or settings
    engine = create_engine(owner, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await series.apply_policies(db, owner.retention_raw_days, owner.retention_1h_days)
            await db.execute(
                text(
                    "SELECT add_retention_policy('alert_event', CAST(:d AS interval), "
                    "if_not_exists => true)"
                ),
                {"d": timedelta(days=owner.alert_retention_days)},
            )
            for table in ("sample", "sample_status", "alert_event"):
                await db.execute(
                    text(
                        "SELECT drop_chunks(CAST(:t AS regclass), "
                        "older_than => now() - interval '29 days')"
                    ),
                    {"t": table},
                )
            await db.commit()
    finally:
        await engine.dispose()


async def _cycles(settings: Settings, rows: list[tuple[int, int, int, float]]) -> None:
    """(minutes ago, nodes, duration_ms, lag_s) poller cycles of a made-up shard."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            now = datetime.now(UTC)
            for ago, nodes, duration, lag in rows:
                db.add(
                    PollerCycle(
                        at=now - timedelta(minutes=ago),
                        shard="tsh",
                        nodes=nodes,
                        items=nodes * 10,
                        samples=nodes * 10,
                        errors=0,
                        duration_ms=duration,
                        lag_s=lag,
                    )
                )
            await db.commit()
    finally:
        await engine.dispose()


def test_poller_metrics_from_the_cycle_table(settings: Settings) -> None:
    run(_wipe(settings))

    async def go() -> metrics.Metrics:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(
                    text("DELETE FROM poller_cycle WHERE at > now() - interval '10 minutes'")
                )
                await db.commit()
                empty = await metrics.gather_poller(db, settings)
                assert empty["system.poller.cycles_per_min"][0] == 0  # a dead poller reads as dead
                assert empty["system.poller.last_cycle_age_s"][0] == 9999.0
                return empty
        finally:
            await engine.dispose()

    try:
        run(go())
        # 5 cycles in the last 5 minutes: 1/min; avg of 1000..3000 ms = 2000; worst lag 150 s
        run(_cycles(settings, [(0, 7, 1000, 1.0), (1, 6, 2000, 2.0), (2, 6, 2000, 150.0),
                               (3, 6, 3000, 0.5), (4, 6, 2000, 0.1)]))  # fmt: skip

        async def read() -> metrics.Metrics:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    return await metrics.gather_poller(db, settings)
            finally:
                await engine.dispose()

        m = run(read())
        assert m["system.poller.cycles_per_min"][0] == 1.0
        assert m["system.poller.avg_cycle_ms"][0] == 2000.0
        assert m["system.poller.nodes_per_cycle"][0] == 7.0  # the LAST cycle
        assert m["system.poller.max_lag_s"][0] == 150.0
        assert m["system.poller.lag_cycles"][0] == 2.5  # 150 s of a 60 s cycle
        assert m["system.poller.last_cycle_age_s"][0] < 30
        assert all(k.startswith("system.poller.") for k in m)
    finally:
        run(_wipe(settings))


def test_collector_writes_samples_of_the_internal_node(settings: Settings) -> None:
    run(_wipe(settings))
    run(_cycles(settings, [(0, 4, 1500, 0.2)]))

    async def go() -> tuple[dict[str, float], int, int, int]:
        engine = create_engine(settings, pool_size=1)
        factory = create_session_factory(engine)
        try:
            first = await collector.collect_once(factory, settings)
            await collector.collect_once(factory, settings)  # second round: same items, new samples
            async with factory() as db:
                nodes = (
                    (await db.execute(select(Node).where(Node.origin == "internal")))
                    .scalars()
                    .all()
                )
                assert [n.sys_name for n in nodes] == [
                    "zt-nms-self"
                ]  # one node, however many rounds
                assert nodes[0].is_internal
                items = (
                    (
                        await db.execute(
                            select(CatalogItem).where(CatalogItem.node_id == nodes[0].id)
                        )
                    )
                    .scalars()
                    .all()
                )
                assert all(i.metric_key.startswith("system.") for i in items)
                assert all(i.oid.startswith("internal:") for i in items)  # not an SNMP OID
                mons = (
                    (
                        await db.execute(
                            select(MonitoredItem)
                            .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                            .where(CatalogItem.node_id == nodes[0].id)
                        )
                    )
                    .scalars()
                    .all()
                )
                assert {m.origin for m in mons} == {"internal"}
                assert all(m.enabled and m.last_value is not None and m.last_at for m in mons)
                n_samples = (
                    await db.execute(
                        text("SELECT count(*) FROM sample WHERE item_id = ANY(:ids)"),
                        {"ids": [i.id for i in items]},
                    )
                ).scalar_one()
                return first, len(items), len(mons), int(n_samples)
        finally:
            await engine.dispose()

    try:
        values, items, mons, samples = run(go())
        assert values["system.poller.nodes_per_cycle"] == 4.0
        assert items == mons == len(values)
        assert samples == 2 * len(values)  # one sample per metric per round
    finally:
        run(_wipe(settings))


def test_the_internal_node_is_never_a_network_node(settings: Settings) -> None:
    run(_wipe(settings))
    run(_cycles(settings, [(0, 4, 1500, 0.2)]))
    viewer = make_user(settings, UserRole.VIEWER, tag="shvw")
    operator = make_user(settings, UserRole.OPERATOR, tag="shop")

    async def prepare() -> dict[str, int]:
        engine = create_engine(settings, pool_size=1)
        factory = create_session_factory(engine)
        try:
            await collector.collect_once(factory, settings)
            async with factory() as db:
                before = await dashboard.node_counts(db)
                node = await selfnode.ensure_self_node(db)
                assert node.mon_status == "unmonitored"
                return {"id": node.id, "total": before["total"]}
        finally:
            await engine.dispose()

    try:
        info = run(prepare())

        async def checks() -> None:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    # counts, POP list, exports, topology: none of them see it
                    assert (await dashboard.node_counts(db))["total"] == info["total"]
                    assert all(
                        s.name != "zt-nms-self"
                        for s, _n in (await pops.list_pops(db, per_page=500)).rows
                    )
                    _head, rows = await export.nodes_table(db, export.Filter())
                    assert all("127.0.0.254" not in r for r in rows)
                    _h, site_rows = await export.sites_table(db, export.Filter())
                    assert all(r[0] != "zt-nms-self" for r in site_rows)
                    g = await graph.build_graph(db, graph.Filters(isolated=True))
                    assert all(
                        n["data"].get("mgmt_ip") != "127.0.0.254" for n in g["elements"]["nodes"]
                    )
                    # the poller never selects its items (they are fed by code, not by SNMP)
                    due = (
                        (await db.execute(runner.DUE_SQL, {"total": 1, "idx": 0, "skip": []}))
                        .mappings()
                        .all()
                    )
                    assert not [r for r in due if r["metric_key"].startswith("system.")]
            finally:
                await engine.dispose()

        run(checks())
        with client_for(settings, MODULES) as c:
            login(c, viewer)
            assert "127.0.0.254" not in c.get("/inventory/nodes").text
            assert "zt-nms-self" not in c.get("/inventory/nodes").text
            assert "zt-nms-self" not in c.get("/inventory/pops").text
            assert "zt-nms-self" not in c.get("/api/v1/pops").text
            # the live validator is for operators (A9-01): a viewer is refused
            assert c.get("/m/validators/result", params={"q": "zt-nms-self"}).status_code == 403
            c.cookies.clear()
            login(c, operator)
            found = c.get("/m/validators/result", params={"q": "zt-nms-self"})
            assert "Nada coincide" in found.text  # not searchable as a node or a site
            graph_json = c.get("/api/v1/topology/graph", params={"isolated": "1"}).text
            assert "127.0.0.254" not in graph_json
    finally:
        cleanup(settings)
        run(_wipe(settings))


def test_database_metrics(settings: Settings) -> None:
    import asyncio

    async def go() -> None:
        engine = create_engine(settings, pool_size=3)
        factory = create_session_factory(engine)
        try:
            async with factory() as db:
                base = await metrics.gather_db(db, settings)
                await db.execute(text("DELETE FROM sample WHERE item_id = 987654321"))
                await db.execute(
                    text(
                        "INSERT INTO sample (time, item_id, value) "
                        "SELECT now(), 987654321, g FROM generate_series(1, 25) g"
                    )
                )
                await db.commit()
            async with factory() as db:
                after = await metrics.gather_db(db, settings)
                assert (
                    after["system.db.samples_per_min"][0] - base["system.db.samples_per_min"][0]
                    >= 25
                )
                assert after["system.db.hypertable_bytes"][0] > 0  # the hypertables have chunks
                assert (
                    after["system.db.size_bytes"][0] >= after["system.db.hypertable_bytes"][0] * 0.5
                )
                conns, pct = (
                    after["system.db.connections"][0],
                    after["system.db.connections_pct"][0],
                )
                assert conns >= 1
                assert 0 < pct < 100
                async with db.bind.connect() as conn:  # type: ignore[union-attr]
                    max_conns = (
                        await conn.execute(text("SELECT current_setting('max_connections')::int"))
                    ).scalar_one()
                assert abs(pct - 100.0 * conns / max_conns) < 5  # connections over max_connections
                assert all(k.startswith("system.db.") for k in after)

                # a query running for more than a second is counted while it runs
                async def slow() -> None:
                    async with factory() as other:
                        await other.execute(text("SELECT pg_sleep(2.5)"))

                task = asyncio.create_task(slow())
                await asyncio.sleep(1.6)
                async with factory() as probe:
                    during = await metrics.gather_db(probe, settings)
                await task
                assert during["system.db.slow_queries"][0] >= 1
                async with factory() as probe:
                    idle = await metrics.gather_db(probe, settings)
                assert idle["system.db.slow_queries"][0] == 0
        finally:
            async with factory() as db:
                await db.execute(text("DELETE FROM sample WHERE item_id = 987654321"))
                await db.commit()
            await engine.dispose()

    run(go())


def test_trapd_metrics_from_its_snapshots(settings: Settings) -> None:
    from ztnms.core.models import SystemStat

    async def clean() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(text("DELETE FROM system_stat WHERE source = 'trapd'"))
                await db.commit()
        finally:
            await engine.dispose()

    async def snapshots(rows: list[tuple[float, dict[str, object]]]) -> None:
        """(minutes ago, counters) rows as the receiver writes them."""
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                now = datetime.now(UTC)
                for ago, data in rows:
                    db.add(SystemStat(source="trapd", at=now - timedelta(minutes=ago), data=data))
                await db.commit()
        finally:
            await engine.dispose()

    async def read() -> metrics.Metrics:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                return await metrics.gather_trapd(db, settings)
        finally:
            await engine.dispose()

    run(clean())
    try:
        silent = run(read())  # no snapshot lately: the receiver is not running
        assert silent["system.trapd.stats_age_s"][0] == 9999.0
        assert silent["system.trapd.received_per_min"][0] == 0.0
        now = datetime.now(UTC).timestamp()
        run(snapshots([
            (4, {"started_at": now - 3600, "received": 100, "unknown_source": 10, "duplicates": 4,
                 "last_trap_at": now - 400}),
            (0, {"started_at": now - 3600, "received": 140, "unknown_source": 14, "duplicates": 8,
                 "last_trap_at": now - 20}),
        ]))  # fmt: skip
        m = run(read())
        assert m["system.trapd.received_per_min"][0] == 10.0  # 40 traps in 4 minutes
        assert m["system.trapd.uncorrelated_per_min"][0] == 1.0  # 4 from unknown sources
        assert m["system.trapd.deduplicated_per_min"][0] == 1.0
        assert 15 < m["system.trapd.silent_s"][0] < 40  # last trap 20 s ago
        assert m["system.trapd.stats_age_s"][0] < 30
        assert all(k.startswith("system.trapd.") for k in m)
        # a restart (new started_at) resets the counters: no negative rates
        run(clean())
        run(snapshots([
            (3, {"started_at": now - 3600, "received": 500, "last_trap_at": now - 100}),
            (0, {"started_at": now - 60, "received": 2, "last_trap_at": now - 30}),
        ]))  # fmt: skip
        assert (
            run(read())["system.trapd.received_per_min"][0] == 0.0
        )  # one snapshot of this process
        # never received anything since it started: silence counts from the start
        run(clean())
        run(snapshots([(0, {"started_at": now - 900, "received": 0, "last_trap_at": None})]))
        assert 880 < run(read())["system.trapd.silent_s"][0] < 940
    finally:
        run(clean())


def test_the_receiver_writes_its_counters(settings: Settings) -> None:
    from ztnms.modules.alerting.trapd import TrapPipeline

    async def go() -> dict[str, object]:
        engine = create_engine(settings, pool_size=1)
        factory = create_session_factory(engine)
        try:
            async with factory() as db:
                await db.execute(text("DELETE FROM system_stat WHERE source = 'trapd'"))
                await db.commit()
            pipe = TrapPipeline(factory, settings)
            pipe.stats.received, pipe.stats.unknown_source, pipe.stats.duplicates = 7, 3, 2
            pipe.stats.last_at = 1234.5
            await pipe.write_stats()
            async with factory() as db:
                row = (
                    await db.execute(text("SELECT data FROM system_stat WHERE source = 'trapd'"))
                ).scalar_one()
                await db.execute(text("DELETE FROM system_stat WHERE source = 'trapd'"))
                await db.commit()
                return dict(row)
        finally:
            await engine.dispose()

    data = run(go())
    assert (data["received"], data["unknown_source"], data["duplicates"]) == (7, 3, 2)
    assert data["last_trap_at"] == 1234.5
    assert "started_at" in data


def test_discovery_metrics(settings: Settings) -> None:
    from ztnms.core import inventory as inv
    from ztnms.core.models import NodeStage

    async def go() -> None:
        engine = create_engine(settings, pool_size=1)
        factory = create_session_factory(engine)
        try:
            async with factory() as db:
                base = await metrics.gather_discovery(db, settings)
                site = await inv.save_site(db, site=None, name="tsh-disc")
                nodes = []
                for i in range(1, 4):
                    n = await inv.create_node(
                        db, mgmt_ip=f"198.18.90.{i}", site_id=site.id, role=inv.NodeRole.OTHER,
                        snmp_credential_id=None,
                    )  # fmt: skip
                    nodes.append(n)
                nodes[2].last_discovery_at = datetime.now(UTC) - timedelta(seconds=120)
                db.add(
                    NodeStage(node_id=nodes[0].id, stage="identify", status="pending", result={})
                )
                db.add(
                    NodeStage(node_id=nodes[0].id, stage="discover", status="pending", result={})
                )
                db.add(
                    NodeStage(node_id=nodes[1].id, stage="identify", status="running", result={})
                )
                db.add(NodeStage(node_id=nodes[2].id, stage="identify", status="ok", result={}))
                await db.commit()
            async with factory() as db:
                m = await metrics.gather_discovery(db, settings)
                assert (
                    m["system.discovery.pending"][0] - base["system.discovery.pending"][0] == 1
                )  # NODES, not stages
                assert m["system.discovery.running"][0] - base["system.discovery.running"][0] == 1
                assert m["system.discovery.last_completed_age_s"][0] < 130
                assert m["system.discovery.last_completed_ts"][0] > 1.7e9
                assert all(k.startswith("system.discovery.") for k in m)
        finally:
            async with factory() as db:
                await db.execute(text("DELETE FROM node WHERE host(mgmt_ip) LIKE '198.18.90.%'"))
                await db.execute(text("DELETE FROM site WHERE name = 'tsh-disc'"))
                await db.commit()
            await engine.dispose()

    run(go())


def _beat(settings: Settings, *, age_s: float = 0, quiet_s: float = 0, **data: object) -> None:
    """Replace the receiver's sign of life with one of ``age_s``, without traps for ``quiet_s``."""
    from ztnms.core.models import SystemStat

    async def go() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(text("DELETE FROM system_stat WHERE source = 'trapd'"))
                now = datetime.now(UTC)
                db.add(
                    SystemStat(
                        source="trapd",
                        at=now - timedelta(seconds=age_s),
                        data={
                            "started_at": 1,
                            "received": 0,
                            "listening": True,
                            "last_trap_at": now.timestamp() - quiet_s,
                            **data,
                        },
                    )
                )
                await db.commit()
        finally:
            await engine.dispose()

    run(go())


def test_health_api_status_codes(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metrics, "_STARTED", -1e9)  # long after the startup grace
    _beat(settings)
    run(_wipe(settings))
    viewer = make_user(settings, UserRole.VIEWER, tag="hapi")

    async def set_value(metric: str, value: float | None, *, age_s: float | None = None) -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(
                    text(
                        "UPDATE monitored_item m SET "
                        "last_value = COALESCE(:v, m.last_value), "
                        "last_at = CASE WHEN CAST(:age AS float8) IS NULL THEN m.last_at "
                        "ELSE now() - make_interval(secs => CAST(:age AS float8)) END "
                        "FROM catalog_item c WHERE c.id = m.catalog_item_id "
                        "AND m.origin = 'internal' "
                        "AND (:metric = '*' OR c.metric_key = :metric)"
                    ),
                    {"v": value, "metric": metric, "age": age_s},
                )
                await db.commit()
        finally:
            await engine.dispose()

    async def collect() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            await collector.collect_once(create_session_factory(engine), settings)
        finally:
            await engine.dispose()

    try:
        with client_for(settings, MODULES) as c:
            assert c.get("/api/v1/system/health").status_code in (401, 303)  # needs a session
            login(c, viewer)
            nothing = c.get("/api/v1/system/health")  # the collector has not run yet
            assert nothing.status_code == 200
            assert nothing.json()["status"] == "unknown"

            run(_cycles(settings, [(0, 4, 1500, 0.2), (1, 4, 1500, 0.1)]))
            run(collect())
            ok = c.get("/api/v1/system/health")
            assert ok.status_code == 200, ok.text
            body = ok.json()
            assert body["status"] == "ok"
            assert set(body["subsystems"]) == {"poller", "db", "trapd", "discovery", "storage"}
            poller = body["subsystems"]["poller"]
            assert poller["status"] == "ok"
            assert (
                poller["metrics"]["nodes_per_cycle"] == 4.0
            )  # keys without the system.poller. prefix
            assert {"cycles_per_min", "avg_cycle_ms", "lag_cycles"} <= set(poller["metrics"])
            assert "connections" in body["subsystems"]["db"]["metrics"]
            assert "pending" in body["subsystems"]["discovery"]["metrics"]
            assert body["collector"]["age_s"] < 60

            # a degraded component -> 503, with the reason
            run(set_value("system.poller.unreachable_nodes", 12.0))
            bad = c.get("/api/v1/system/health")
            assert bad.status_code == 503
            assert bad.json()["status"] == "degraded"
            assert bad.json()["subsystems"]["poller"]["status"] == "degraded"
            assert "12 nodos" in bad.json()["subsystems"]["poller"]["reasons"][0]
            assert bad.json()["subsystems"]["db"]["status"] == "ok"  # the others stay as they were
            run(set_value("system.poller.unreachable_nodes", 0.0))
            run(set_value("system.db.connections_pct", 91.0))
            db_bad = c.get("/api/v1/system/health")
            assert db_bad.status_code == 503
            assert db_bad.json()["subsystems"]["db"]["status"] == "degraded"
            run(set_value("system.db.connections_pct", 10.0))
            # no traps for a while, receiver up: healthy, and it says so
            _beat(settings, quiet_s=900)
            quiet = c.get("/api/v1/system/health")
            assert quiet.status_code == 200
            trapd = quiet.json()["subsystems"]["trapd"]
            assert (trapd["status"], trapd["label"]) == ("ok", "Sano, sin traps recientes")
            page = c.get("/m/selfhealth/").text
            assert "Sano, sin traps recientes" in page
            assert "El receptor está escuchando. Sin traps hace 15 min." in page
            # the receiver itself stops reporting: degraded at once, not at the next collection
            _beat(settings, age_s=600)
            tr = c.get("/api/v1/system/health")
            assert tr.status_code == 503
            assert "no reporta" in tr.json()["subsystems"]["trapd"]["reasons"][0]
            assert "label" not in tr.json()["subsystems"]["trapd"]
            _beat(settings, failing=5)
            assert c.get("/api/v1/system/health").status_code == 503
            _beat(settings)
            assert c.get("/api/v1/system/health").status_code == 200  # recovered
            # the collector itself stopped
            run(set_value("*", None, age_s=900.0))
            stale = c.get("/api/v1/system/health")
            assert stale.status_code == 503
            assert stale.json()["subsystems"]["collector"]["status"] == "degraded"
    finally:
        cleanup(settings)
        run(_wipe(settings))


def test_system_tab(settings: Settings) -> None:
    _beat(settings)
    run(_wipe(settings))
    viewer = make_user(settings, UserRole.VIEWER, tag="stab")

    async def collect() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            await collector.collect_once(create_session_factory(engine), settings)
        finally:
            await engine.dispose()

    async def set_value(metric: str, value: float) -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(
                    text(
                        "UPDATE monitored_item m SET last_value = :v FROM catalog_item c "
                        "WHERE c.id = m.catalog_item_id AND m.origin = 'internal' "
                        "AND c.metric_key = :k"
                    ),
                    {"v": value, "k": metric},
                )
                await db.commit()
        finally:
            await engine.dispose()

    try:
        with client_for(settings, MODULES) as c:
            assert c.get("/m/selfhealth/").status_code in (401, 303)
            login(c, viewer)
            assert ">Sistema<" in c.get("/").text  # the tab
            empty = c.get("/m/selfhealth/")
            assert empty.status_code == 200
            assert "todavía no escribió" in empty.text  # honest before the first collection
            run(_cycles(settings, [(0, 4, 1500, 0.2)]))
            run(collect())
            run(collect())  # two points: enough for a sparkline
            page = c.get("/m/selfhealth/")
            assert page.status_code == 200
            assert 'hx-trigger="every 30s"' in page.text  # refreshes by itself
            for card in ("card-poller", "card-db", "card-trapd", "card-discovery"):
                assert f'id="{card}"' in page.text, card
            for label in ("Ciclos por minuto", "Tiempo promedio por ciclo", "Nodos por ciclo",
                          "Nodos con timeout", "Nodos inalcanzables", "Tareas activas",
                          "Atraso máximo", "Tamaño de las hypertables", "Muestras por minuto",
                          "Conexiones", "Consultas lentas", "Traps por minuto",
                          "Sin correlacionar", "Deduplicados", "Nodos pendientes",
                          "Discovery en curso", "Último completado"):  # fmt: skip
                assert label in page.text, label
            assert page.text.count('<svg class="spark"') == 3  # poller, database, traps
            assert "<polyline" in page.text  # real points, not the empty box
            assert "light-ok" in page.text
            assert "style=" not in page.text  # CSP: no inline styles
            assert "Estado general" in page.text

            frag = c.get("/m/selfhealth/panels")
            assert frag.status_code == 200
            assert "<html" not in frag.text

            # a degraded poller turns its light red and says why; the others keep theirs
            run(set_value("system.poller.unreachable_nodes", 12.0))
            bad = c.get("/m/selfhealth/panels").text
            card = bad[bad.index('id="card-poller"') : bad.index('id="card-db"')]
            assert "light-down" in card
            assert "Degradado" in card
            assert "12 nodos inalcanzables" in card
            assert "light-down" not in bad[bad.index('id="card-db"') :]
            # amber when it is on its way there
            run(set_value("system.poller.unreachable_nodes", 6.0))
            amber = c.get("/m/selfhealth/panels").text
            assert (
                "light-warn" in amber[amber.index('id="card-poller"') : amber.index('id="card-db"')]
            )
    finally:
        cleanup(settings)
        run(_wipe(settings))


def test_notices_are_events_written_once_per_change(settings: Settings) -> None:
    from ztnms.core.models import Event
    from ztnms.modules.selfhealth import notices

    kinds = [n.kind for n in notices.NOTICES]
    assert kinds == [
        "system.poller.unreachable_spike",
        "system.db.pool_pressure",
        "system.storage.disk_low",
        "system.storage.backup",
        "system.storage.retention",
        "system.trapd.silent",
    ]

    async def go() -> list[tuple[str, str, str, int | None]]:
        engine = create_engine(settings, pool_size=1)
        factory = create_session_factory(engine)
        try:
            async with factory() as db:
                await db.execute(text("DELETE FROM event WHERE kind LIKE 'system.%'"))
                node = await selfnode.ensure_self_node(db)
                await db.commit()
            calm = {"system.poller.unreachable_nodes": 2, "system.db.connections_pct": 30,
                    "system.trapd.expected_sources": 2, "system.trapd.silent_s": 20,
                    "system.trapd.stats_age_s": 10}  # fmt: skip

            async def tick(**over: float) -> list[str]:
                async with factory() as db:
                    out = await notices.evaluate(db, node.id, {**calm, **over})
                    await db.commit()
                    return out

            assert await tick() == []  # nothing wrong: silence
            assert await tick(**{"system.poller.unreachable_nodes": 10}) == [
                "system.poller.unreachable_spike"
            ]
            assert (
                await tick(**{"system.poller.unreachable_nodes": 12}) == []
            )  # still on: not repeated
            assert await tick(**{"system.poller.unreachable_nodes": 9}) == [
                "system.poller.unreachable_spike"
            ]  # recovered
            assert await tick() == []
            assert (
                await tick(**{"system.db.connections_pct": 80.0}) == []
            )  # the limit itself is fine
            assert await tick(**{"system.db.connections_pct": 85.0}) == ["system.db.pool_pressure"]
            assert await tick() == ["system.db.pool_pressure"]  # back to normal: one recovery line
            # without the receiver's values (module off, starting) nothing opens or closes
            async with factory() as db:
                blind = {k: v for k, v in calm.items() if ".trapd." not in k}
                assert await notices.evaluate(db, node.id, blind) == []
                await db.commit()
            # silence alone is never a notice; a receiver that is down or deaf is
            assert await tick(**{"system.trapd.silent_s": 9999}) == []
            assert await tick(**{"system.trapd.listening": 0}) == ["system.trapd.silent"]
            assert await tick() == ["system.trapd.silent"]
            assert await tick(**{"system.trapd.stats_age_s": 400}) == [
                "system.trapd.silent"
            ]  # not reporting
            async with factory() as db:
                rows = (
                    (
                        await db.execute(
                            select(Event).where(Event.kind.like("system.%")).order_by(Event.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                got = [(e.kind, e.severity, e.data["state"], e.node_id) for e in rows]
                await db.execute(text("DELETE FROM event WHERE kind LIKE 'system.%'"))
                await db.commit()
                got.append(("node", "", "", node.id))
                return got
        finally:
            await engine.dispose()

    got = run(go())
    node_id = got[-1][3]
    assert got[:-1] == [
        ("system.poller.unreachable_spike", "warn", "active", node_id),
        ("system.poller.unreachable_spike", "info", "recovered", node_id),
        ("system.db.pool_pressure", "warn", "active", node_id),
        ("system.db.pool_pressure", "info", "recovered", node_id),
        ("system.trapd.silent", "warn", "active", node_id),
        ("system.trapd.silent", "info", "recovered", node_id),
        ("system.trapd.silent", "warn", "active", node_id),
    ]
    run(_wipe(settings))


def test_only_nodes_the_receiver_can_hear_are_expected_to_send_traps(settings: Settings) -> None:
    """The receiver's socket is IPv4: an IPv6 node must not raise the "silent" expectation."""

    async def go() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:

                async def expected() -> float | None:
                    found = await metrics.gather_trapd(db, settings)
                    return found["system.trapd.expected_sources"][0]

                before = await expected()
                assert before is not None
                cred = await inv.save_credential(
                    db,
                    SecretBox(settings.secret_key),
                    credential=None,
                    name="tt-expected-traps",
                    version=inv.SnmpVersion.V2C,
                    community="zt-expected",
                    use_for_traps=True,
                )
                site = await inv.save_site(db, site=None, name="tt-expected-traps")
                for ip, total in (("198.18.77.1", before + 1), ("2001:db8::77", before + 1)):
                    await inv.create_node(
                        db,
                        mgmt_ip=ip,
                        site_id=site.id,
                        role=inv.NodeRole.PE,
                        snmp_credential_id=cred.id,
                    )
                    assert await expected() == total, ip
                await db.rollback()  # nothing is kept
        finally:
            await engine.dispose()

    run(go())


def test_the_receiver_reports_at_once_and_says_when_it_stops_listening(
    settings: Settings,
) -> None:
    from ztnms.modules.alerting.trapd import Server

    async def go() -> None:
        engine = create_engine(settings, pool_size=2)
        factory = create_session_factory(engine)

        async def beats() -> list[dict[str, object]]:
            async with factory() as db:
                rows = await db.execute(
                    text("SELECT data FROM system_stat WHERE source = 'trapd' ORDER BY at")
                )
                return [dict(r) for r in rows.scalars()]

        async def wipe() -> None:
            async with factory() as db:
                await db.execute(text("DELETE FROM system_stat WHERE source = 'trapd'"))
                await db.commit()

        try:
            await wipe()
            server = Server(factory, settings, port=0)
            await server.start("127.0.0.1")
            try:
                for _ in range(100):
                    if await beats():
                        break
                    await asyncio.sleep(0.05)
                (first,) = await beats()  # without waiting a minute, and without any trap
                assert (first["listening"], first["received"]) == (True, 0)
                assert server.listening
                assert server.transport is not None
                server.transport.close()
                assert not server.listening
            finally:
                await server.stop()
        finally:
            await wipe()
            await engine.dispose()

    run(go())


def test_a_notice_about_silence_is_closed_without_claiming_a_recovery(settings: Settings) -> None:
    from ztnms.core.models import Event
    from ztnms.modules.selfhealth import notices

    async def go() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(text("DELETE FROM event WHERE kind = 'system.trapd.silent'"))
                node = await selfnode.ensure_self_node(db)
                await emit(  # as written before ADR-113: no meaning
                    db, "system.trapd.silent", "Sistema: sin recibir traps", node_id=node.id,
                    severity="warn", data={"state": "active"},
                )  # fmt: skip
                up = {"system.trapd.stats_age_s": 5.0, "system.trapd.listening": 1.0}
                assert await notices.evaluate(db, node.id, up) == ["system.trapd.silent"]
                assert await notices.evaluate(db, node.id, up) == []
                last = (
                    await db.execute(
                        select(Event)
                        .where(Event.kind == "system.trapd.silent")
                        .order_by(Event.id.desc())
                        .limit(1)
                    )
                ).scalar_one()
                assert "ya no se considera un problema" in last.message
                assert "volvió" not in last.message
                assert last.data["state"] == "closed"
                await db.rollback()
        finally:
            await engine.dispose()

    run(go())


@pytest.mark.skipif(bool(os.environ.get("ZTNMS_TEST_AS_APP")), reason="writes as the owner")
async def test_the_backup_state_is_read_from_the_runs(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    async with create_session_factory(
        engine
    )() as db:  # everything is rolled back: nothing of the backups stays
        await db.execute(text("DELETE FROM backup_run"))
        await db.execute(
            text(
                "INSERT INTO backup_run (kind, status, finished_at) VALUES "
                "('manual', 'ok', now() - interval '30 hours'), ('manual', 'error', now())"
            )
        )
        got = {k: v for k, (v, _u) in (await metrics.gather_storage(db, settings)).items()}
        assert got["system.storage.backup_failed"] == 1.0
        assert 29.0 < got["system.storage.backup_age_h"] < 31.0
        assert 0.0 < got["system.storage.disk_free_pct"] <= 100.0
        await db.rollback()
    await engine.dispose()
