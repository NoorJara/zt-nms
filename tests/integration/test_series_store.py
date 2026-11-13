"""M6: writing and reading time series (real hypertables of the test database)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import series
from ztnms.core.config import Settings
from ztnms.core.db import create_session_factory

ITEM = 910001  # ids that cannot collide with real catalog items of other tests


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            await db.execute(text("DELETE FROM sample WHERE item_id >= 910000"))
            await db.execute(text("DELETE FROM sample_status WHERE item_id >= 910000"))
            await db.commit()

    await clean()
    yield f
    await clean()


async def test_numeric_series_round_trip_and_bucketing(
    fac: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    async with fac() as db:
        for minutes in range(60, 0, -1):  # one sample a minute for an hour
            await series.write_samples(
                db, now - timedelta(minutes=minutes), [(ITEM, float(minutes))]
            )
        await series.write_samples(
            db, now, [(ITEM + 1, 5.0), (ITEM + 2, 6.0)]
        )  # many items, one call
        await db.commit()
        pts = await series.read_series(db, ITEM, timedelta(hours=1), now=now)
        assert 0 < len(pts) <= series.POINTS
        assert pts[0].at < pts[-1].at
        assert min(p.low for p in pts if p.low is not None) == 1.0
        assert max(p.high for p in pts if p.high is not None) == 60.0
        other = await series.read_series(db, ITEM + 1, timedelta(hours=1), now=now)
        assert [p.value for p in other] == [5.0]
        assert await series.read_series(db, ITEM + 99, timedelta(hours=1), now=now) == []


async def test_long_ranges_read_the_hourly_aggregate(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """Long ranges read ``sample_1h``. Data inserted BEHIND the aggregate's watermark (a backfill)
    is only visible after a refresh, which the background policy does every 30 minutes; here it is
    done by hand, outside a transaction as TimescaleDB requires."""
    now = datetime.now(UTC).replace(microsecond=0)
    async with fac() as db:
        for hours in range(48, 0, -1):
            await series.write_samples(db, now - timedelta(hours=hours), [(ITEM, 10.0 + hours)])
        await db.commit()
    conn = await asyncpg.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        database=settings.db_name,
    )
    try:
        await conn.execute(
            "CALL refresh_continuous_aggregate('sample_1h', now() - interval '3 days', now())"
        )
    finally:
        await conn.close()
    async with fac() as db:
        pts = await series.read_series(db, ITEM, timedelta(days=7), now=now)
        assert len(pts) >= 40
        assert all(p.low is not None and p.high is not None for p in pts)
        assert min(p.value for p in pts) <= 12.0
        assert max(p.value for p in pts) >= 57.0


async def test_status_series_and_change_detection(fac: async_sessionmaker[AsyncSession]) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    async with fac() as db:
        await series.write_status(
            db, now - timedelta(hours=30), [(ITEM, "up")]
        )  # before the window
        await series.write_status(db, now - timedelta(minutes=30), [(ITEM, "down")])
        await series.write_status(db, now - timedelta(minutes=5), [(ITEM, "up")])
        await db.commit()
        # the state in force at the start of the window is included, so the chart starts correct
        pts = await series.read_status(db, ITEM, timedelta(hours=1), now=now)
        assert [p.value for p in pts] == ["up", "down", "up"]
        assert await series.last_status(db, [ITEM, ITEM + 5]) == {ITEM: "up"}
        assert await series.last_status(db, []) == {}


async def test_policies_are_idempotent(fac: async_sessionmaker[AsyncSession]) -> None:
    async with fac() as db:
        await series.apply_policies(db, 30, 365)
        await series.apply_policies(db, 30, 365)
        await series.apply_policies(db, 14, 180)  # a new value replaces the old one
        jobs = (
            await db.execute(
                text(
                    "SELECT hypertable_name, proc_name, config FROM timescaledb_information.jobs "
                    "WHERE hypertable_name IN ('sample', 'sample_status', 'sample_1h')"
                )
            )
        ).all()
        retention = {r[0]: r[2]["drop_after"] for r in jobs if r[1] == "policy_retention"}
        assert retention["sample"] == "14 days"
        assert retention["sample_1h"] == "180 days"
        assert sum(1 for r in jobs if r[1] == "policy_compression") == 1
        await series.apply_policies(db, 30, 365)  # leave the test database as the default
        await db.commit()
