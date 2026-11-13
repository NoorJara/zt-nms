"""M6: migration 0012 creates the time-series schema (hypertables + 1 h continuous aggregate with
real-time aggregation) and is reversible."""

import asyncio

import asyncpg
from alembic import command

from ztnms.core.config import Settings
from ztnms.core.migrations import alembic_config


def test_series_schema_up_and_down(settings: Settings) -> None:
    scratch = "ztnms_mig0012"

    def conn_args(db: str) -> dict[str, object]:
        return {
            "host": settings.db_host,
            "port": settings.db_port,
            "user": settings.db_user,
            "password": settings.db_password.get_secret_value(),
            "database": db,
        }

    async def run(db: str, sql: str) -> list[asyncpg.Record]:
        conn = await asyncpg.connect(**conn_args(db))  # type: ignore[arg-type]
        try:
            return await conn.fetch(sql)
        finally:
            await conn.close()

    asyncio.run(run("postgres", f'DROP DATABASE IF EXISTS "{scratch}"'))
    asyncio.run(run("postgres", f'CREATE DATABASE "{scratch}"'))
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0012")
        tables = {
            r["hypertable_name"]
            for r in asyncio.run(
                run(scratch, "SELECT hypertable_name FROM timescaledb_information.hypertables")
            )
        }
        assert {"sample", "sample_status"} <= tables
        aggs = asyncio.run(
            run(
                scratch,
                "SELECT view_name, materialized_only "
                "FROM timescaledb_information.continuous_aggregates",
            )
        )
        assert [(r["view_name"], r["materialized_only"]) for r in aggs] == [("sample_1h", False)]
        asyncio.run(
            run(
                scratch,
                "INSERT INTO sample (time, item_id, value) VALUES "
                # inside the PREVIOUS full hour: both samples share one 1 h bucket near an hour edge
                "(date_trunc('hour', now()) - interval '50 minutes', 7, 10), "
                "(date_trunc('hour', now()) - interval '40 minutes', 7, 20), "
                "(date_trunc('hour', now()) - interval '40 minutes', 8, 5)",
            )
        )
        # real-time aggregation: the 1 h view answers with data that was never materialized
        rows = asyncio.run(
            run(scratch, "SELECT item_id, avg, min, max, n FROM sample_1h ORDER BY item_id")
        )
        got = [(r["item_id"], r["avg"], r["min"], r["max"], r["n"]) for r in rows]
        assert got == [(7, 15.0, 10.0, 20.0, 2), (8, 5.0, 5.0, 5.0, 1)]
        cols = {
            r["column_name"]
            for r in asyncio.run(
                run(
                    scratch,
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'monitored_item'",
                )
            )
        }
        assert {"last_value", "last_text", "last_at", "last_error", "last_polled_at"} <= cols
        command.downgrade(cfg, "0011")
        left = asyncio.run(
            run(
                scratch,
                "SELECT to_regclass('sample') AS a, to_regclass('sample_1h') AS b, "
                "to_regclass('poller_cycle') AS c",
            )
        )
        assert (left[0]["a"], left[0]["b"], left[0]["c"]) == (None, None, None)
    finally:
        asyncio.run(run("postgres", f'DROP DATABASE IF EXISTS "{scratch}"'))
