"""A6-05: the evaluator works on alarms it read earlier. An operator's resolution that completed in
between must not be undone (state, closing author, number of closing events)."""

import contextlib
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core.db import create_session_factory
from ztnms.core.models import Alert
from ztnms.modules.alerting import service

KEY = "tw_a605-dedup"


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            await db.execute(
                text(
                    "DELETE FROM alert_event WHERE alert_id IN "
                    "(SELECT id FROM alert WHERE dedup_key = :k)"
                ),
                {"k": KEY},
            )
            await db.execute(delete(Alert).where(Alert.dedup_key == KEY))
            await db.commit()

    await clean()
    yield f
    await clean()


async def _open_acknowledged(f: async_sessionmaker[AsyncSession]) -> int:
    async with f() as db:
        alert = Alert(
            dedup_key=KEY, source="rule", severity="warning", state="acknowledged", title="t"
        )
        db.add(alert)
        await db.commit()
        return alert.id


async def _manually_resolve(f: async_sessionmaker[AsyncSession], alert_id: int) -> None:
    async with f() as db:
        alert = await db.get(Alert, alert_id, with_for_update=True)
        assert alert is not None
        await service.resolve(db, alert, by="operador1", reason="manual")
        await db.commit()


async def test_an_escalation_from_a_stale_read_does_not_reopen_a_resolved_alarm(
    fac: async_sessionmaker[AsyncSession],
) -> None:
    alert_id = await _open_acknowledged(fac)
    async with fac() as evaluator:
        stale = await evaluator.get(Alert, alert_id)  # the pass reads it acknowledged
        assert stale is not None
        assert stale.state == "acknowledged"
        await _manually_resolve(fac, alert_id)  # the operator resolves it meanwhile
        await service.change_severity(evaluator, stale, "critical", rule_key="r", value=99.0)
        await evaluator.commit()
    async with fac() as db:
        final = await db.get(Alert, alert_id)
        assert final is not None
        assert final.state == "resolved", "the escalation brought a resolved alarm back"
        assert final.resolved_by == "operador1"


async def test_an_automatic_closure_does_not_replace_the_operators_closure(
    fac: async_sessionmaker[AsyncSession],
) -> None:
    alert_id = await _open_acknowledged(fac)
    async with fac() as evaluator:
        stale = await evaluator.get(Alert, alert_id)
        assert stale is not None
        await _manually_resolve(fac, alert_id)
        with contextlib.suppress(service.AlertError):  # already resolved: refusing is correct
            await service.resolve(evaluator, stale, by="auto", reason="recuperada")
        await evaluator.commit()
    async with fac() as db:
        final = await db.get(Alert, alert_id)
        assert final is not None
        assert final.resolved_by == "operador1"
        closings = (
            await db.execute(
                text("SELECT count(*) FROM alert_event WHERE alert_id = :a AND kind = 'resolved'"),
                {"a": alert_id},
            )
        ).scalar_one()
        assert closings == 1
