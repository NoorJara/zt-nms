"""M12 / Part 3 (ADR-045): the cross with zt-nms, the PostgreSQL cache and the snapshot, against the
FICTITIOUS lab graph. When the source stops answering the last data is served with its age."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.conftest import LAB_NEO4J_PASSWORD, LAB_NEO4J_USER
from ztnms.core import inventory as inv
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import DataSource, DataSourceCache, Node, Site
from ztnms.modules.datasources import cache, service, transport
from ztnms.modules.datasources.sync import sync_source

NAME = "tdc_lab"
DEAD = "bolt://127.0.0.1:1"


@pytest.fixture
async def db(settings: Settings, lab_neo4j: str) -> AsyncIterator["tuple[object, Settings]"]:
    engine = create_engine(settings, pool_size=2)
    factory = create_session_factory(engine)
    async with factory() as s:
        await _wipe(s)
    try:
        yield factory, settings
    finally:
        async with factory() as s:
            await _wipe(s)
        await engine.dispose()


async def _wipe(s: "object") -> None:
    sites = select(Site.id).where(Site.nemonico.like("ZLT%"))
    await s.execute(delete(Node).where(Node.site_id.in_(sites)))  # type: ignore[attr-defined]
    await s.execute(delete(Site).where(Site.nemonico.like("ZLT%")))  # type: ignore[attr-defined]
    await s.execute(delete(DataSource).where(DataSource.name == NAME))  # type: ignore[attr-defined]
    await s.commit()  # type: ignore[attr-defined]


async def _source(s: "object", settings: Settings, *, uri: str = "bolt://127.0.0.1:7687",
                  ttl: int = 300) -> DataSource:  # fmt: skip
    box = service.secret_box(settings.secret_key)
    data = service.SourceInput(
        "neo4j", NAME, uri, LAB_NEO4J_USER, LAB_NEO4J_PASSWORD, "", ttl, 3600, True
    )
    src = await service.save(s, box, data)  # type: ignore[arg-type]
    await s.commit()  # type: ignore[attr-defined]
    return src


async def test_pop_view_live_then_cached_then_stale_when_the_source_is_down(db: tuple) -> None:  # type: ignore[type-arg]
    factory, settings = db
    box = service.secret_box(settings.secret_key)
    async with factory() as s:
        src = await _source(s, settings)
        (v1,) = await transport.pop_views(s, box, "ZL010")
        assert v1["pop"].state == "live"
        pop = v1["pop"].data
        assert pop["found"]
        assert [h["name"] for h in pop["hosts"]][:2] == ["zl010-er1", "zl010-er2"]
        (v2,) = await transport.pop_views(s, box, "ZL010")
        assert v2["pop"].state == "cache"  # the TTL has not passed: no second query
        assert v2["pop"].data == pop
        assert v2["pop"].age_s is not None
        # the source goes away (and its TTL is over): the last answer is served, marked stale
        src = await s.get(DataSource, src.id)
        src.uri, src.cache_ttl_s = DEAD, 0
        await s.commit()
        (v3,) = await transport.pop_views(s, box, "ZL010")
        assert v3["pop"].state == "stale"
        assert v3["pop"].data == pop
        assert v3["pop"].age_s is not None
        assert v3["pop"].error
        assert LAB_NEO4J_PASSWORD not in v3["pop"].error
        assert src.last_status == "unreachable"
        # nothing stored for another POP: unavailable, with the reason, never an exception
        (v4,) = await transport.pop_views(s, box, "ZL011")
        assert v4["pop"].state == "unavailable"
        assert v4["pop"].data is None
        assert v4["pop"].error


async def test_a_place_that_does_not_exist_is_an_answer_not_an_error(db: tuple) -> None:  # type: ignore[type-arg]
    factory, settings = db
    box = service.secret_box(settings.secret_key)
    async with factory() as s:
        await _source(s, settings)
        (v,) = await transport.pop_views(s, box, "NOPE99")
        assert v["pop"].state == "live"
        assert v["pop"].data == {"found": False, "nemo": "NOPE99"}


async def test_path_to_another_place_physical_by_default(db: tuple) -> None:  # type: ignore[type-arg]
    factory, settings = db
    box = service.secret_box(settings.secret_key)
    async with factory() as s:
        await _source(s, settings)
        (v,) = await transport.pop_views(s, box, "ZL001", path_to="ZL004")
        assert v["path"].data["sites"] == ["ZL001", "ZL002", "ZL004"]
        (w,) = await transport.pop_views(s, box, "ZL001", path_to="ZL004", include_logical=True)
        assert w["path"].data["sites"] == ["ZL001", "ZL004"]  # a different cache key


async def test_a_node_is_matched_by_management_ip_and_then_by_name(db: tuple) -> None:  # type: ignore[type-arg]
    factory, settings = db
    box = service.secret_box(settings.secret_key)
    async with factory() as s:
        await _source(s, settings)
        site = await inv.save_site(s, site=None, name="tdc site")
        await pops.apply_fields(s, site, nemonico="ZLT01")
        by_ip = await inv.create_node(
            s,
            mgmt_ip="172.31.10.23",
            site_id=site.id,
            role=inv.NodeRole.OTHER,
            snmp_credential_id=None,
        )
        by_name = await inv.create_node(
            s,
            mgmt_ip="198.18.200.9",
            site_id=site.id,
            role=inv.NodeRole.OTHER,
            snmp_credential_id=None,
        )
        by_name.sys_name = "ZL010-ER1"
        unmatched = await inv.create_node(
            s,
            mgmt_ip="198.18.200.10",
            site_id=site.id,
            role=inv.NodeRole.OTHER,
            snmp_credential_id=None,
        )
        await s.commit()
        (a,) = await transport.node_views(s, box, by_ip)
        assert a["node"].data["found"]
        assert (a["node"].data["match"], a["node"].data["host"]["name"]) == ("ip", "zl011-er1")
        assert a["node"].data["links"]  # its neighbours
        assert a["node"].data["radios"]
        assert [x["uid"] for x in a["node"].data["services"]] == ["svc-003"]
        (b,) = await transport.node_views(s, box, by_name)
        assert (b["node"].data["match"], b["node"].data["host"]["name"]) == ("nombre", "zl010-er1")
        (c,) = await transport.node_views(s, box, unmatched)
        assert c["node"].data == {"found": False}  # no host: an answer, not an error


async def test_the_snapshot_keeps_answering_when_the_source_is_down(db: tuple) -> None:  # type: ignore[type-arg]
    factory, settings = db
    box = service.secret_box(settings.secret_key)
    async with factory() as s:
        src = await _source(s, settings)
        site = await inv.save_site(s, site=None, name="tdc snap")
        await pops.apply_fields(s, site, nemonico="ZLT02")
        node = await inv.create_node(
            s,
            mgmt_ip="172.31.10.16",
            site_id=site.id,
            role=inv.NodeRole.OTHER,
            snmp_credential_id=None,
        )
        await s.commit()
        summary = await sync_source(s, box, src)
        await s.commit()
        assert summary["ok"]
        snap = summary["snapshot"]
        assert snap["errors"] == 0
        assert snap["stored"] >= 2  # at least this POP and this node
        assert src.last_sync_at is not None
        rows = (
            await s.execute(select(DataSourceCache).where(DataSourceCache.source_id == src.id))
        ).scalars()
        assert {r.origin for r in rows} == {"snapshot"}
        # the source stops answering and the TTL is over: the snapshot is what the page shows
        src = await s.get(DataSource, src.id)
        src.uri, src.cache_ttl_s = DEAD, 0
        await s.commit()
        (v,) = await transport.node_views(s, box, node)
        assert v["node"].state == "stale"
        assert v["node"].origin == "snapshot"
        assert v["node"].data["host"]["name"] == "zl009-er1"
        assert v["node"].age_s is not None
        # the POP of zt-nms (nemonic ZLT02) has no Lugar in the graph: also a stored answer
        (p,) = await transport.pop_views(s, box, "ZLT02")
        assert p["pop"].state == "stale"
        assert p["pop"].data == {"found": False, "nemo": "ZLT02"}


async def test_a_source_that_just_failed_is_not_asked_again_at_once(db: tuple) -> None:  # type: ignore[type-arg]
    factory, settings = db
    async with factory() as s:
        src = await _source(s, settings, uri=DEAD)
        calls = 0

        async def fetch() -> dict[str, int]:
            nonlocal calls
            calls += 1
            from ztnms.modules.datasources.client import SourceError

            raise SourceError("sin respuesta: simulated")

        first = await cache.get(s, src, "k", fetch)
        second = await cache.get(s, src, "k", fetch)
        assert first.state == second.state == "unavailable"
        assert calls == 1  # the second view did not wait for a source known to be down


async def test_snapshot_write_failure_keeps_the_last_committed_cache(
    db: tuple[async_sessionmaker[AsyncSession], Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, settings = db
    box = service.secret_box(settings.secret_key)
    async with factory() as session:
        source = await _source(session, settings)
        source_id = source.id
        await cache.store(session, source_id, "test-snapshot", {"version": "last-good"})
        await session.commit()

        async def broken_snapshot(
            session: AsyncSession, _box: SecretBox, source: DataSource
        ) -> None:
            await cache.store(session, source.id, "test-snapshot", {"version": "incomplete"})
            await session.execute(text("SELECT 1 / 0"))

        monkeypatch.setattr(transport, "snapshot", broken_snapshot)
        summary = await sync_source(session, box, source)
        await session.commit()
        assert summary["ok"]
        assert "error" in summary["snapshot"]

    async with factory() as session:
        row = await session.get(DataSourceCache, (source_id, "test-snapshot"))
        assert row is not None
        assert row.payload == {"version": "last-good"}
        source = await session.get(DataSource, source_id)
        assert source is not None
        assert source.last_status == "ok"
        assert source.last_sync_summary == summary
