# ruff: noqa: E501  (SQL strings read better one per line)
"""Migration 0026: catalog_item.origin (default discovery) and batch_custom_item; reversible."""

import asyncio

import asyncpg
from alembic import command

from ztnms.core.config import Settings
from ztnms.core.migrations import alembic_config


def test_custom_items_migration_up_and_down(settings: Settings) -> None:
    scratch = "ztnms_mig0026"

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
        command.upgrade(cfg, "0025")
        sql(scratch, "INSERT INTO site (name, nemonico, tipo) VALUES ('s', 'TMG26', 'POP')")
        sql(
            scratch,
            "INSERT INTO node (mgmt_ip, role, site_id) SELECT '198.18.250.1', 'otro', id FROM site",
        )
        sql(
            scratch,
            "INSERT INTO catalog_item (node_id, category, metric_key, instance, oid, value_type, suggested_interval_s)"
            " SELECT id, 'base', 'cpu.load', '', '1.3.6.1.2.1.1.3', 'gauge', 300 FROM node",
        )
        command.upgrade(cfg, "0026")
        assert sql(scratch, "SELECT origin FROM catalog_item")[0]["origin"] == "discovery"
        sql(
            scratch,
            "INSERT INTO catalog_item (node_id, category, metric_key, instance, oid, value_type, suggested_interval_s, origin)"
            " SELECT id, 'custom', 'custom.x', '', '1.3.6.1.2.1.1.4', 'gauge', 300, 'custom' FROM node",
        )
        try:
            sql(
                scratch,
                "INSERT INTO catalog_item (node_id, category, metric_key, instance, oid, value_type, suggested_interval_s,"
                " origin) SELECT id, 'base', 'k', '', '1.3.6.1.2.1.1.5', 'gauge', 300, 'zzz' FROM node",
            )
            raised = False
        except asyncpg.CheckViolationError:
            raised = True
        assert raised
        sql(
            scratch,
            "INSERT INTO batch_custom_item (batch, name, oid, value_type) VALUES ('b','n','1.3.6.1.2.1.1.3','gauge')",
        )
        command.downgrade(cfg, "0025")
        assert sql(scratch, "SELECT count(*) AS n FROM catalog_item")[0]["n"] == 1  # custom removed
        assert not sql(scratch, "SELECT to_regclass('batch_custom_item') AS t")[0]["t"]
    finally:
        sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
