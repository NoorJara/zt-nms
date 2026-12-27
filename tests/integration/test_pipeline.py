"""Onboarding pipeline (ARCHITECTURE 4.9) against the test DB with fake stages: order, failure ->
blocked dependents, skipped by policy, retry, interrupted recovery, per-scope parallel limit,
re-discovery scheduling, and the vendor/model hint of the real identify stage."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import inventory as inv
from ztnms.core import pipeline
from ztnms.core import policy as pol
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_session_factory
from ztnms.core.models import Node, NodeStage, Site
from ztnms.core.modules import PipelineStage, StageContext, StageOutcome, StageStatus

SITE = "tp-pipeline"
CALLS: list[tuple[int, str]] = []
ACTIVE_NOW: dict[str, int] = {"now": 0, "max": 0}


async def _ok(ctx: StageContext) -> StageOutcome:
    CALLS.append((ctx.node_id, "a"))
    ACTIVE_NOW["now"] += 1
    ACTIVE_NOW["max"] = max(ACTIVE_NOW["max"], ACTIVE_NOW["now"])
    await asyncio.sleep(0.05)
    ACTIVE_NOW["now"] -= 1
    return StageOutcome(StageStatus.OK, result={"summary": "hecho"})


async def _fail(ctx: StageContext) -> StageOutcome:
    CALLS.append((ctx.node_id, "b"))
    return StageOutcome(StageStatus.FAILED, "sin respuesta")


async def _after_b(ctx: StageContext) -> StageOutcome:
    CALLS.append((ctx.node_id, "c"))
    return StageOutcome(StageStatus.OK)


async def _optics(ctx: StageContext) -> StageOutcome:
    CALLS.append((ctx.node_id, "d"))
    return StageOutcome(StageStatus.OK)


STAGES = (
    PipelineStage("a", "A", 10, _ok),
    PipelineStage("b", "B", 20, _fail, depends_on=("a",)),
    PipelineStage("c", "C", 30, _after_b, depends_on=("b",)),
    PipelineStage(
        "d",
        "D",
        40,
        _optics,
        depends_on=("a",),
        enabled=lambda p: p.part_enabled(pol.Category.OPTICS),
    ),
)


@pytest.fixture
async def factory(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    fac = create_session_factory(engine)
    async with fac() as db:
        await _clean(db)
    CALLS.clear()
    yield fac
    async with fac() as db:
        await _clean(db)


async def _clean(db: AsyncSession) -> None:
    sites = select(Site.id).where(Site.name.like(f"{SITE}%"))
    await db.execute(delete(Node).where(Node.site_id.in_(sites)))
    await db.execute(delete(Site).where(Site.name.like(f"{SITE}%")))
    await db.execute(text("DELETE FROM snmp_credential WHERE name LIKE 'tp-pipeline%'"))
    await db.execute(text("DELETE FROM policy WHERE scope IN ('global', 'role')"))
    await db.commit()


async def _nodes(fac: async_sessionmaker[AsyncSession], n: int, site: str = SITE) -> list[int]:
    async with fac() as db:
        s = await inv.save_site(db, site=None, name=site)
        ids = []
        for i in range(n):
            node = await inv.create_node(
                db,
                mgmt_ip=f"198.18.210.{i + 1 + 100 * (site != SITE)}",
                site_id=s.id,
                role=inv.NodeRole.ACCESS,
                snmp_credential_id=None,
            )
            ids.append(node.id)
        await db.commit()
        return ids


async def _rows(fac: async_sessionmaker[AsyncSession], node_id: int) -> dict[str, NodeStage]:
    async with fac() as db:
        return await pipeline.node_stages(db, node_id)


async def test_order_failure_blocks_dependents_and_policy_skips(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    (node_id,) = await _nodes(factory, 1)
    async with factory() as db:
        site_id = (await db.get(Node, node_id)).site_id  # type: ignore[union-attr]
        await pol.save_policy(
            db, pol.Scope.SITE, {"discover_optics": False}, user_id=None, site_id=site_id
        )
        queued = await pipeline.enqueue(db, node_id, STAGES)
        await db.commit()
    assert queued == ["a", "b", "c", "d"]
    await pipeline.Scheduler(factory, settings, STAGES).drain()
    rows = await _rows(factory, node_id)
    assert [c for n, c in CALLS if n == node_id] == ["a", "b"]
    assert rows["a"].status == "ok"
    assert rows["a"].result == {"summary": "hecho"}
    assert rows["b"].status == "failed"
    assert rows["b"].reason == "sin respuesta"
    assert rows["c"].status == "blocked"
    assert rows["c"].reason == "bloqueada por «B»"
    assert rows["d"].status == "skipped"
    assert rows["d"].reason == "omitida por política"

    # Retry only "b": its dependent "c" is queued again too; "a" is untouched.
    async with factory() as db:
        assert await pipeline.enqueue(db, node_id, STAGES, only=["b"]) == ["b", "c"]
        await db.commit()
    await pipeline.Scheduler(factory, settings, STAGES).drain()
    rows = await _rows(factory, node_id)
    assert rows["a"].attempts == 1
    assert rows["b"].attempts == 2
    assert rows["c"].status == "blocked"


async def test_interrupted_stages_are_recovered(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    (node_id,) = await _nodes(factory, 1)
    async with factory() as db:
        await pipeline.enqueue(db, node_id, STAGES[:1])
        await db.execute(update(NodeStage).values(status="running"))
        await db.commit()
    assert await pipeline.recover_interrupted(factory) >= 1
    await pipeline.Scheduler(factory, settings, STAGES[:1]).drain()
    assert (await _rows(factory, node_id))["a"].status == "ok"


async def test_parallel_limit_of_the_scope_that_set_it(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await _nodes(factory, 6)
    async with factory() as db:
        site_id = (await db.get(Node, ids[0])).site_id  # type: ignore[union-attr]
        await pol.save_policy(
            db, pol.Scope.SITE, {"discovery_parallel": 2}, user_id=None, site_id=site_id
        )
        for node_id in ids:
            await pipeline.enqueue(db, node_id, STAGES[:1])
        await db.commit()
    ACTIVE_NOW.update(now=0, max=0)
    await pipeline.Scheduler(factory, settings, STAGES[:1]).drain()
    assert ACTIVE_NOW["max"] == 2
    assert sorted(n for n, _ in CALLS) == sorted(ids)


async def test_rediscovery_is_scheduled_by_policy(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    old, fresh = await _nodes(factory, 2)
    async with factory() as db:
        now = datetime.now(UTC)
        await db.execute(
            update(Node).where(Node.id == old).values(last_discovery_at=now - timedelta(hours=30))
        )
        await db.execute(
            update(Node).where(Node.id == fresh).values(last_discovery_at=now - timedelta(hours=1))
        )
        await db.commit()
    await pipeline.schedule_rediscovery(factory, settings, STAGES[:1])
    assert "a" in await _rows(factory, old)
    assert await _rows(factory, fresh) == {}
    # rediscovery_hours = 0: only on demand
    async with factory() as db:
        await pol.save_policy(db, pol.Scope.GLOBAL, {"rediscovery_hours": 0}, user_id=None)
        await db.execute(delete(NodeStage).where(NodeStage.node_id == old))
        await db.commit()
    await pipeline.schedule_rediscovery(factory, settings, STAGES[:1])
    assert await _rows(factory, old) == {}


async def test_identify_stage_checks_the_hint(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    from ztnms.modules.discovery.stages import identify_stage

    box = SecretBox(settings.secret_key)
    async with factory() as db:
        site = await inv.save_site(db, site=None, name=f"{SITE}-pista")
        cred = await inv.save_credential(
            db,
            box,
            credential=None,
            name=f"{SITE}-cred",
            version=inv.SnmpVersion.V2C,
            community="zt-huawei",
        )
        wrong = await inv.create_node(
            db,
            mgmt_ip="172.31.10.11",
            site_id=site.id,
            role=inv.NodeRole.PE,
            snmp_credential_id=cred.id,
            hint_vendor="Cisco",
            hint_model="ASR 920",
        )
        silent = await inv.create_node(
            db,
            mgmt_ip="172.31.10.98",
            site_id=site.id,
            role=inv.NodeRole.PE,
            snmp_credential_id=cred.id,
            hint_vendor="Huawei",
            hint_model="ATN 910C",
        )
        await db.commit()
    eff = pol.EffectivePolicy({"snmp_timeout_s": pol.Valued(1.0, "x")})
    out = await identify_stage(StageContext(wrong.id, factory, settings, eff))
    assert out.status is StageStatus.OK
    assert "vendor indicado «Cisco», detectado «Huawei»" in out.result["hint_mismatch"]
    out = await identify_stage(StageContext(silent.id, factory, settings, eff))
    assert out.status is StageStatus.FAILED
    async with factory() as db:
        node = await db.get(Node, silent.id)
        assert node is not None
        assert (node.vendor, node.model, node.profile_id) == ("Huawei", "ATN 910C", "huawei-vrp")
        assert node.attrs["hint"]["used"] is True
        await db.execute(delete(Node).where(Node.site_id == site.id))
        await db.execute(text("DELETE FROM snmp_credential WHERE name = :n"), {"n": f"{SITE}-cred"})
        await db.commit()


async def test_rediscovery_interval_comes_from_the_environment_unless_a_policy_sets_it(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """M10: ZTNMS_REDISCOVERY_INTERVAL_S is the default; a policy with hours wins; 0 = off."""
    (node,) = await _nodes(factory, 1)
    async with factory() as db:
        await db.execute(delete(NodeStage).where(NodeStage.node_id == node))
        await db.execute(
            update(Node)
            .where(Node.id == node)
            .values(last_discovery_at=datetime.now(UTC) - timedelta(hours=2))
        )
        await db.commit()
    hourly = settings.model_copy(update={"rediscovery_interval_s": 3600})
    daily = settings.model_copy(update={"rediscovery_interval_s": 86400})
    off = settings.model_copy(update={"rediscovery_interval_s": 0})
    await pipeline.schedule_rediscovery(factory, daily, STAGES[:1])
    assert await _rows(factory, node) == {}  # 2 h < 24 h
    await pipeline.schedule_rediscovery(factory, off, STAGES[:1])
    assert await _rows(factory, node) == {}  # 0 = only on demand
    await pipeline.schedule_rediscovery(factory, hourly, STAGES[:1])
    assert "a" in await _rows(factory, node)  # 2 h >= 1 h
    async with factory() as db:  # a policy that sets the hours beats the environment
        await db.execute(delete(NodeStage).where(NodeStage.node_id == node))
        await pol.save_policy(db, pol.Scope.GLOBAL, {"rediscovery_hours": 48}, user_id=None)
        await db.commit()
    await pipeline.schedule_rediscovery(factory, hourly, STAGES[:1])
    assert await _rows(factory, node) == {}


async def test_rediscovery_window_controls_only_the_periodic_scheduler(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    (node_id,) = await _nodes(factory, 1)
    closed = datetime(2026, 1, 24, 0, tzinfo=UTC)
    opened = datetime(2026, 1, 24, 2, tzinfo=UTC)
    async with factory() as db:
        await db.execute(
            update(Node)
            .where(Node.id == node_id)
            .values(last_discovery_at=closed - timedelta(days=2))
        )
        await pol.save_policy(
            db,
            pol.Scope.NODE,
            {
                "rediscovery_hours": 1,
                "rediscovery_window": "5 22:00-06:00 America/Santiago",
            },
            node_id=node_id,
            user_id=None,
        )
        await db.commit()

    await pipeline.schedule_rediscovery(factory, settings, STAGES[:1], now=closed)
    assert await _rows(factory, node_id) == {}
    await pipeline.schedule_rediscovery(factory, settings, STAGES[:1], now=opened)
    assert "a" in await _rows(factory, node_id)
    async with factory() as db:
        await db.execute(delete(NodeStage).where(NodeStage.node_id == node_id))
        await pipeline.enqueue(db, node_id, STAGES[:1])
        await db.commit()
    assert "a" in await _rows(factory, node_id)


async def test_a_stage_whose_result_could_not_be_saved_does_not_stay_running_forever(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A4-01: the database refuses the write that closes the stage. The stage must come back."""
    (node_id,) = await _nodes(factory, 1)
    async with factory() as db:
        await pipeline.enqueue(db, node_id, STAGES[:1])
        await db.commit()
    real_finish = pipeline._finish

    async def refuses(*_a: object, **_k: object) -> None:
        raise ConnectionError("the database went away")

    monkeypatch.setattr(pipeline, "_finish", refuses)
    monkeypatch.setattr(pipeline, "FINISH_RETRY_S", 0.0)
    sched = pipeline.Scheduler(factory, settings, STAGES[:1])
    await sched.tick()
    await asyncio.gather(*(t for t, _ in sched.running.values()), return_exceptions=True)
    assert (await _rows(factory, node_id))["a"].status == "running"  # stuck, as the audit found

    monkeypatch.setattr(pipeline, "_finish", real_finish)
    monkeypatch.setattr(pipeline, "ORPHAN_AFTER_S", 0.0)
    await sched.drain()
    assert (await _rows(factory, node_id))["a"].status == "ok"


async def test_a_single_refused_write_is_retried_and_the_stage_ends_normally(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (node_id,) = await _nodes(factory, 1)
    async with factory() as db:
        await pipeline.enqueue(db, node_id, STAGES[:1])
        await db.commit()
    real_finish = pipeline._finish
    calls = {"n": 0}

    async def flaky(*a: object, **k: object) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("a transient failure")
        await real_finish(*a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(pipeline, "_finish", flaky)
    monkeypatch.setattr(pipeline, "FINISH_RETRY_S", 0.0)
    await pipeline.Scheduler(factory, settings, STAGES[:1]).drain()
    assert calls["n"] == 2
    assert (await _rows(factory, node_id))["a"].status == "ok"
