"""Migration 0027: alert_rule accepts the batch scope and carries the batch code; reversible."""

import asyncio

import asyncpg
from alembic import command

from ztnms.core.config import Settings
from ztnms.core.migrations import alembic_config


def test_batch_scope_migration_up_and_down(settings: Settings) -> None:
    scratch = "ztnms_mig0027"

    async def run(db: str, sql: str) -> list[asyncpg.Record]:
        conn = await asyncpg.connect(
            host=settings.db_host, port=settings.db_port, user=settings.db_user,
            password=settings.db_password.get_secret_value(), database=db,
        )  # fmt: skip
        try:
            return await conn.fetch(sql)
        finally:
            await conn.close()

    def sql(db: str, text: str) -> list[asyncpg.Record]:
        return asyncio.run(run(db, text))

    insert = (
        "INSERT INTO alert_rule (name, metric_key, scope_kind, scope_value, op, severity)"
        " VALUES ('r', 'cpu.usage', 'lote', 'b1', 'gt', 'warning')"
    )
    sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
    sql("postgres", f'CREATE DATABASE "{scratch}"')
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0026")
        try:
            sql(scratch, "INSERT INTO alert_rule (name, metric_key, scope_kind, op, severity)"
                         " VALUES ('r', 'm', 'lote', 'gt', 'warning')")  # fmt: skip
            raised = False
        except asyncpg.CheckViolationError:
            raised = True
        assert raised  # before: only global / node / item
        sql(scratch, "INSERT INTO alert_rule (name, metric_key, op, severity)"
                     " VALUES ('g', 'm', 'gt', 'warning')")  # fmt: skip
        command.upgrade(cfg, "0027")
        sql(scratch, insert)
        assert sql(scratch, "SELECT count(*) AS n FROM alert_rule")[0]["n"] == 2
        command.downgrade(cfg, "0026")
        assert sql(scratch, "SELECT count(*) AS n FROM alert_rule")[0]["n"] == 1  # batch rule gone
    finally:
        sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
