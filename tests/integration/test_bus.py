"""PostgreSQL LISTEN/NOTIFY bus and the worker runner (core tasks + module workers)."""

import asyncio
import contextlib

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from ztnms import cli
from ztnms.core import workers
from ztnms.core.bus import WAKEUP_TIMER, PgBus, notify
from ztnms.core.config import Settings
from ztnms.core.db import create_session_factory
from ztnms.core.modules import LoadedModules, ProcessRole, WorkerContext, WorkerSpec


async def _first(it, n: int) -> list[str]:  # type: ignore[no-untyped-def]
    out: list[str] = []
    async with asyncio.timeout(10):
        async for item in it:
            out.append(item)
            if len(out) == n:
                break
    return out


async def test_publish_reaches_subscriber(settings: Settings) -> None:
    bus = PgBus(settings)
    sub = bus.wakeups("zt_test_bus", interval=30)
    first = asyncio.create_task(_first(sub, 1))
    await asyncio.sleep(0.5)  # let LISTEN happen
    await bus.publish("zt_test_bus", "hello")
    assert await first == ["hello"]
    await sub.aclose()
    await bus.close()


async def test_timer_wakeup_without_notifications(settings: Settings) -> None:
    sub = PgBus(settings).wakeups("zt_test_quiet", interval=0.3)
    assert await _first(sub, 2) == [WAKEUP_TIMER, WAKEUP_TIMER]
    await sub.aclose()


async def test_transactional_notify_only_on_commit(settings: Settings, engine: AsyncEngine) -> None:
    sub = PgBus(settings).wakeups("zt_test_tx", interval=30)
    got = asyncio.create_task(_first(sub, 1))
    await asyncio.sleep(0.5)
    factory = create_session_factory(engine)
    async with factory() as db:
        await notify(db, "zt_test_tx", "rolled-back")
        await db.rollback()
    async with factory() as db:
        await notify(db, "zt_test_tx", "committed")
        await db.commit()
    assert await got == ["committed"]
    await sub.aclose()


async def test_worker_runner_gives_db_and_bus_to_core_tasks(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[WorkerContext] = []

    async def task(ctx: WorkerContext) -> None:
        seen.append(ctx)
        assert ctx.db is not None
        assert ctx.bus is not None
        async with ctx.db() as db:
            await notify(db, "zt_test_runner", "x")
            await db.commit()

    monkeypatch.setattr(
        workers, "core_workers", lambda _modules: (WorkerSpec("t", ProcessRole.WORKER, task),)
    )
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(20):
            code = await cli._run_workers(settings, LoadedModules(()), ProcessRole.WORKER)
    assert code == 0
    assert [c.module for c in seen] == ["core"]
