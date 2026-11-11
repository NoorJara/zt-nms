"""zt-db is up, migrated, and ships the extensions the architecture relies on."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


async def test_postgres_16(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        version = (await conn.execute(text("SHOW server_version_num"))).scalar_one()
    assert 160000 <= int(version) < 170000


async def test_extensions_installed(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT extname, extversion FROM pg_extension"
                " WHERE extname IN ('timescaledb', 'vector')"
            )
        )
        installed = dict(rows.all())
    assert set(installed) == {"timescaledb", "vector"}, "run `make migrate`"


async def test_alembic_at_baseline(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        rev = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
    assert rev == "0001"


async def test_timescale_hypertable_and_vector_work(engine: AsyncEngine) -> None:
    """Smoke test inside a rolled-back transaction: nothing is left in the database."""
    async with engine.connect() as conn, conn.begin() as tx:
        await conn.execute(
            text("CREATE TABLE zt_smoke_ht (time timestamptz NOT NULL, v double precision)")
        )
        await conn.execute(text("SELECT create_hypertable('zt_smoke_ht', by_range('time'))"))
        dist = await conn.execute(text("SELECT '[1,2,3]'::vector <-> '[1,2,4]'::vector"))
        assert dist.scalar_one() == 1.0
        await tx.rollback()
