"""Migrations 0047 and 0048 (ADR-111): up, down and up again."""

import asyncio

import asyncpg
from alembic import command

from ztnms.core.config import Settings
from ztnms.core.migrations import alembic_config


def test_identity_consent_migrations_up_and_down(settings: Settings) -> None:
    scratch = "ztnms_mig0048"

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

    def triggers() -> int:
        query = "SELECT count(*) AS n FROM pg_trigger WHERE tgname LIKE '%consent_void'"
        return int(sql(scratch, query)[0]["n"])

    sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
    sql("postgres", f'CREATE DATABASE "{scratch}"')
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0046")
        sql(
            scratch,
            "INSERT INTO app_setting (key, value) "
            "VALUES ('ssh.hostkey_report_until', '\"2099-01-01\"')",
        )
        command.upgrade(cfg, "0048")
        assert triggers() == 5
        assert not sql(scratch, "SELECT 1 FROM app_setting WHERE key LIKE 'ssh.hostkey_report%'")
        # a default that changes with no node does nothing and does not fail
        default = "INSERT INTO app_setting (key, value) VALUES ('cli.default_method', '\"telnet\"')"
        sql(scratch, default)
        command.downgrade(cfg, "0047")
        assert triggers() == 2
        command.downgrade(cfg, "0046")
        assert triggers() == 0
        command.upgrade(cfg, "0048")
        assert triggers() == 5
    finally:
        sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
