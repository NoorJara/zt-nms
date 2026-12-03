"""M8/D4: background import jobs: chunked progress, resume, cancel, staggered discovery.

Synthetic data only (198.18.80.0/24). The "device" side is simulated: the test completes the queued
onboarding stages itself, so no SNMP is ever sent.
"""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select, text, update

from tests.integration.webtools import author_id, cleanup, client_for, login, make_user
from ztnms.core import candidates, import_jobs
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import ImportJob, Node, NodeCandidate, NodeStage, Site
from ztnms.core.modules import PipelineStage, StageContext, StageOutcome, load_modules
from ztnms.core.roles import UserRole

BATCH = "00000000-0000-0000-0000-000000000080"


async def _noop(ctx: StageContext) -> StageOutcome:  # never runs: the test finishes stages itself
    raise AssertionError("not run")


STAGES = [PipelineStage("identify", "Identificar", 10, _noop)]


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(ImportJob).where(ImportJob.batch == BATCH))
            await db.execute(delete(Node).where(text("host(mgmt_ip) LIKE '198.18.80.%'")))
            await db.execute(delete(NodeCandidate).where(NodeCandidate.batch == BATCH))
            await db.execute(
                delete(Site).where(Site.nemonico.like("TJ%") | (Site.name == "SIN-POP"))
            )
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings, n: int) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            for i in range(1, n + 1):
                db.add(
                    NodeCandidate(
                        batch=BATCH,
                        source="xlsx",
                        line_no=i + 1,
                        mgmt_ip=f"198.18.80.{i}",
                        status="pending",
                        data={
                            "kind": "node",
                            "action": "create",
                            "name": f"tj-node-{i}",
                            "nemonico": f"TJ{i % 4}",
                            "pop": {"name": f"tj pop {i % 4}"},
                            "pop_new": True,
                            "role": "otro",
                            "notes": [],
                        },
                    )
                )
            await db.commit()
    finally:
        await engine.dispose()


def run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(coro)


async def _with_factory(settings: Settings, fn):  # type: ignore[no-untyped-def]
    engine = create_engine(settings, pool_size=3)
    try:
        return await fn(create_session_factory(engine))
    finally:
        await engine.dispose()


def test_chunks_progress_and_staggered_discovery(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(_wipe(settings))
    run(_seed(settings, 23))
    monkeypatch.setattr(import_jobs, "CHUNK", 5)

    async def scenario(factory):  # type: ignore[no-untyped-def]
        async with factory() as db:
            job = await import_jobs.create_job(
                db, BATCH, user_id=await author_id(db), discover=True
            )
            again = await import_jobs.create_job(
                db, BATCH, user_id=await author_id(db), discover=True
            )
            assert again.id == job.id  # one live job per batch
            await db.commit()
        assert (await import_jobs.claim(factory)) == job.id
        assert (await import_jobs.claim(factory)) is None  # nobody else can take it
        peak = 0
        stop = asyncio.Event()

        async def device_side() -> None:
            """Completes queued onboarding a little later, like workers would, and samples load."""
            nonlocal peak
            while not stop.is_set():
                async with factory() as db:
                    active = (
                        await db.execute(
                            select(func.count(func.distinct(NodeStage.node_id))).where(
                                NodeStage.status == "pending",
                                NodeStage.node_id.in_(
                                    select(NodeCandidate.node_id).where(
                                        NodeCandidate.batch == BATCH
                                    )
                                ),
                            )
                        )
                    ).scalar_one()
                    peak = max(peak, int(active))
                    await asyncio.sleep(0.05)
                    await db.execute(
                        update(NodeStage).where(NodeStage.status == "pending").values(status="ok")
                    )
                    await db.commit()
                await asyncio.sleep(0.05)

        task = asyncio.create_task(device_side())
        await import_jobs.run_job(factory, job.id, STAGES, concurrency=4, poll_s=0.02)
        stop.set()
        await task
        async with factory() as db:
            done = await db.get(ImportJob, job.id)
            assert done is not None
            nodes = (
                await db.execute(
                    select(func.count())
                    .select_from(Node)
                    .where(text("host(node.mgmt_ip) LIKE '198.18.80.%'"))
                )
            ).scalar_one()
            pops = (
                await db.execute(
                    select(func.count()).select_from(Site).where(Site.nemonico.like("TJ%"))
                )
            ).scalar_one()
            return done, nodes, pops, peak

    done, nodes, pops, peak = run(_with_factory(settings, scenario))
    try:
        assert done.status == "done"
        assert (done.total, done.done, done.nodes_created) == (23, 23, 23)
        assert nodes == 23
        assert pops == 4  # TJ0..TJ3 created once and shared
        assert done.discover_cursor == 23  # every node was onboarded...
        assert 1 <= peak <= 4  # ...never more than the limit at once
    finally:
        run(_wipe(settings))


def test_without_discovery_nothing_is_queued_and_cancel_keeps_what_exists(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(_wipe(settings))
    run(_seed(settings, 12))
    monkeypatch.setattr(import_jobs, "CHUNK", 4)
    real = candidates.confirm_rows
    calls = {"n": 0}

    async def cancelling(db, rows, *, user_id, **kwargs):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        out = await real(db, rows, user_id=user_id, **kwargs)
        if calls["n"] == 1:  # the operator presses "cancelar" after the first chunk
            await import_jobs.request_cancel(db, BATCH)
        return out

    monkeypatch.setattr(candidates, "confirm_rows", cancelling)

    async def scenario(factory):  # type: ignore[no-untyped-def]
        async with factory() as db:
            job = await import_jobs.create_job(
                db, BATCH, user_id=await author_id(db), discover=False
            )
            await db.commit()
        await import_jobs.claim(factory)
        await import_jobs.run_job(factory, job.id, STAGES, concurrency=4, poll_s=0.01)
        async with factory() as db:
            done = await db.get(ImportJob, job.id)
            assert done is not None
            nodes = (
                await db.execute(
                    select(func.count())
                    .select_from(Node)
                    .where(text("host(node.mgmt_ip) LIKE '198.18.80.%'"))
                )
            ).scalar_one()
            stages = (
                await db.execute(
                    select(func.count())
                    .select_from(NodeStage)
                    .join(Node, Node.id == NodeStage.node_id)
                    .where(text("host(node.mgmt_ip) LIKE '198.18.80.%'"))
                )
            ).scalar_one()
            return done, nodes, stages

    done, nodes, stages = run(_with_factory(settings, scenario))
    try:
        assert done.status == "cancelled"
        assert nodes == 4 == done.nodes_created  # the first chunk stays; nothing is undone
        assert stages == 0  # discovery was off
    finally:
        run(_wipe(settings))


def test_a_job_abandoned_by_a_dead_worker_is_resumed(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(_wipe(settings))
    run(_seed(settings, 10))
    monkeypatch.setattr(import_jobs, "CHUNK", 3)

    async def scenario(factory):  # type: ignore[no-untyped-def]
        async with factory() as db:
            job = await import_jobs.create_job(
                db, BATCH, user_id=await author_id(db), discover=False
            )
            await db.commit()
        await import_jobs.claim(factory)
        # the worker dies right after the first chunk: simulate by running one chunk by hand
        async with factory() as db:
            rows = list(
                (
                    await db.execute(
                        select(NodeCandidate)
                        .where(NodeCandidate.batch == BATCH, NodeCandidate.status == "pending")
                        .order_by(NodeCandidate.line_no)
                        .limit(3)
                    )
                ).scalars()
            )
            await candidates.confirm_rows(db, rows, user_id=None)
            j = await db.get(ImportJob, job.id)
            assert j is not None
            j.done = 3
            j.heartbeat_at = datetime.now(UTC) - timedelta(minutes=10)  # nobody has touched it
            await db.commit()
        taken = await import_jobs.claim(factory)  # another worker takes it over
        assert taken == job.id
        await import_jobs.run_job(factory, job.id, STAGES, concurrency=4, poll_s=0.01)
        async with factory() as db:
            done = await db.get(ImportJob, job.id)
            nodes = (
                await db.execute(
                    select(func.count())
                    .select_from(Node)
                    .where(text("host(node.mgmt_ip) LIKE '198.18.80.%'"))
                )
            ).scalar_one()
            return done, nodes

    done, nodes = run(_with_factory(settings, scenario))
    try:
        assert done is not None
        assert done.status == "done"
        assert nodes == 10  # no node twice, none missing
        assert done.nodes_created == 7  # the 3 from the dead worker were already counted by hand
        progress_url = f"/m/discovery/bulk/{BATCH}/progress"
        username = make_user(settings, UserRole.ADMIN)
        with client_for(settings, load_modules(["about", "snmp", "discovery"])) as browser:
            login(browser, username)
            for headers in ({}, {"HX-Request": "true"}):
                reopened = browser.get(progress_url, headers=headers)
                assert reopened.status_code == 200
                assert "Terminada" in reopened.text
                assert "10 de 10 filas procesadas" in reopened.text
                assert "Ver el resultado fila por fila" in reopened.text
    finally:
        run(_wipe(settings))
        cleanup(settings)
