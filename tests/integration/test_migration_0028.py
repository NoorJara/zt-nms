"""Migration 0028: ssh_host_key (audit #1) is additive, keeps the data that was there and is
reversible; its state is constrained."""

import asyncio

import asyncpg
from alembic import command

from ztnms.core.config import Settings
from ztnms.core.migrations import alembic_config


def test_ssh_host_key_migration_up_and_down(settings: Settings) -> None:
    scratch = "ztnms_mig0028"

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

    sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
    sql("postgres", f'CREATE DATABASE "{scratch}"')
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0027")
        assert not sql(scratch, "SELECT 1 FROM pg_tables WHERE tablename = 'ssh_host_key'")
        sql(scratch, "INSERT INTO site (name) VALUES ('s')")
        sql(
            scratch,
            "INSERT INTO node (mgmt_ip, site_id, role) SELECT '198.18.250.1', id, 'otro' FROM site",
        )
        command.upgrade(cfg, "0028")
        assert sql(scratch, "SELECT 1 FROM pg_tables WHERE tablename = 'ssh_host_key'")
        assert sql(scratch, "SELECT count(*) AS n FROM node")[0]["n"] == 1  # nothing was touched
        # nothing is trusted by the migration itself: the table starts empty
        assert sql(scratch, "SELECT count(*) AS n FROM ssh_host_key")[0]["n"] == 0
        sql(scratch, "INSERT INTO ssh_host_key (node_id, fingerprint, state, source) "
                     "SELECT id, 'SHA256:x', 'pending', 'observed' FROM node")  # fmt: skip
        try:
            sql(scratch, "INSERT INTO ssh_host_key (node_id, fingerprint, state, source) "
                         "SELECT id, 'SHA256:y', 'maybe', 'observed' FROM node")  # fmt: skip
            raised = False
        except asyncpg.CheckViolationError:
            raised = True
        assert raised
        command.downgrade(cfg, "0027")
        assert not sql(scratch, "SELECT 1 FROM pg_tables WHERE tablename = 'ssh_host_key'")
        assert sql(scratch, "SELECT count(*) AS n FROM node")[0]["n"] == 1
    finally:
        sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
