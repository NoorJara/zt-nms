"""zt-db is up, migrated, and ships the extensions the architecture relies on."""

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

import ztnms.core.models  # noqa: F401
from ztnms.core.config import Settings
from ztnms.core.db import Base
from ztnms.core.migrations import migration_status
from ztnms.core.modules import load_modules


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


async def test_core_migrations_up_to_date(engine: AsyncEngine, settings: Settings) -> None:
    status = await migration_status(engine, settings, load_modules(settings.module_names))
    assert status.up_to_date, f"pending branches {status.pending}: run `make migrate`"


async def test_orm_models_match_database(engine: AsyncEngine) -> None:
    """Models and migrations must not drift (alembic autogenerate finds nothing to do)."""
    import importlib

    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    from ztnms.core.modules import MODULES_DIR

    for d in MODULES_DIR.iterdir():  # every module's tables belong to the metadata
        if (d / "models.py").is_file():
            importlib.import_module(f"ztnms.modules.{d.name}.models")

    def diff(conn: Connection) -> list[object]:
        ctx = MigrationContext.configure(conn)
        return list(compare_metadata(ctx, Base.metadata))

    async with engine.connect() as conn:
        changes = await conn.run_sync(diff)
    # Ignore extension-owned objects (TimescaleDB/pgvector) that are not in our metadata.
    ours = [c for c in changes if not _is_foreign(c)]
    assert ours == []


# Time-series tables are raw SQL hypertables (migration 0012), not ORM models: their indexes and
# the continuous aggregate belong to TimescaleDB.
SERIES_TABLES = ("sample", "sample_status", "sample_1h", "alert_event")


def _is_foreign(change: object) -> bool:
    text = repr(change)
    if ("remove_index" in text or "remove_table" in text) and any(t in text for t in SERIES_TABLES):
        return True
    return (
        "remove_table" in text
        and "alembic_version" not in text
        and not any(
            t in text
            for t in (
                "app_user",
                "user_session",
                "document",
                "module_state",
                "app_setting",
                "snmp_credential",
                "site",
                "node",
            )
        )
    )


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
