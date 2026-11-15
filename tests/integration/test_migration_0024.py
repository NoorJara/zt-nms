"""Migration 0024: only site types stay in ``pop_type`` (a type in use is never removed) and a data
source can be of any type the code knows (no CHECK)."""

import asyncio

import asyncpg
from alembic import command

from ztnms.core.config import Settings
from ztnms.core.migrations import alembic_config


def test_site_types_and_source_types_migration(settings: Settings) -> None:
    scratch = "ztnms_mig0024"

    async def run(db: str, sql: str, *args: object) -> list[asyncpg.Record]:
        conn = await asyncpg.connect(
            host=settings.db_host,
            port=settings.db_port,
            user=settings.db_user,
            password=settings.db_password.get_secret_value(),
            database=db,
        )
        try:
            return await conn.fetch(sql, *args)
        finally:
            await conn.close()

    def sql(db: str, text: str, *args: object) -> list[asyncpg.Record]:
        return asyncio.run(run(db, text, *args))

    def types() -> set[str]:
        return {r["code"] for r in sql(scratch, "SELECT code FROM pop_type")}

    sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
    sql("postgres", f'CREATE DATABASE "{scratch}"')
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0023")
        assert {"CORE", "ACCESO", "TRANSPORTE", "RE", "POP", "NOC", "DATACENTER"} <= types()
        sql(scratch, "INSERT INTO site (name, nemonico, tipo) VALUES ('uso', 'TMG01', 'CORE')")
        bad = "INSERT INTO data_source (type, name, uri) VALUES ('zabbix', 'z', 'https://z')"
        try:
            sql(scratch, bad)
            raised = False
        except asyncpg.CheckViolationError:
            raised = True
        assert raised  # before: only neo4j

        command.upgrade(cfg, "0024")
        left = types()
        assert {"RE", "POP", "NOC", "DATACENTER"} <= left  # the site types stay
        assert "CORE" in left  # in use by a POP: never removed
        assert not left & {"ACCESO", "AGREGACION", "RAN-4G", "RAN-5G", "TRANSPORTE"}
        sql(scratch, bad)  # a source of another type is accepted: the code decides which exist
        assert sql(scratch, "SELECT count(*) AS n FROM data_source")[0]["n"] == 1

        sql(scratch, "DELETE FROM data_source")
        command.downgrade(cfg, "0023")
        assert {"ACCESO", "TRANSPORTE", "RAN-5G"} <= types()  # back as they were
        try:
            sql(scratch, bad)
            raised = False
        except asyncpg.CheckViolationError:
            raised = True
        assert raised
    finally:
        sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
