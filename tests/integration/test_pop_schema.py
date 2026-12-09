"""M8: migration 0014 (POP fields on ``site``) is additive, loses nothing and is reversible."""

import asyncio

import asyncpg
from alembic import command

from ztnms.core.config import Settings
from ztnms.core.migrations import alembic_config


def test_pop_schema_is_additive_and_reversible(settings: Settings) -> None:
    scratch = "ztnms_mig0014"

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

    sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
    sql("postgres", f'CREATE DATABASE "{scratch}"')
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0013")
        # sites as the lab/operators had them: free text, collisions, empty after cleaning, long
        names = [
            "lab-snmpsim",
            "Lab SnmpSim",  # same code after normalizing -> collision
            "***",  # nothing valid left
            "a-very-long-site-name-that-exceeds-twenty-chars",
            "ZZ904",
        ]
        for n in names:
            sql(scratch, "INSERT INTO site (name, region) VALUES ($1, 'R')", n)
        sql(scratch, "UPDATE site SET lat = 123.0, lon = 10.0 WHERE name = 'ZZ904'")  # bad lat
        before = {r["name"]: r["region"] for r in sql(scratch, "SELECT name, region FROM site")}

        command.upgrade(cfg, "0014")
        rows = sql(scratch, "SELECT id, name, region, nemonico, tipo, lat, lon, attrs FROM site")
        assert {r["name"]: r["region"] for r in rows} == before  # nothing lost or renamed
        codes = [r["nemonico"] for r in rows]
        assert len(set(codes)) == len(codes)  # unique, including the collision
        assert all(1 <= len(c) <= 20 and c == c.upper() for c in codes)
        by_name = {r["name"]: r for r in rows}
        assert by_name["***"]["nemonico"].startswith("POP-")
        assert by_name["ZZ904"]["nemonico"] == "ZZ904"
        assert by_name["ZZ904"]["lat"] is None  # out of range: moved to attrs, not lost
        assert '"lat_invalid": 123' in by_name["ZZ904"]["attrs"]
        assert {r["code"] for r in sql(scratch, "SELECT code FROM pop_type")} >= {
            "CORE", "AGREGACION", "RAN-4G", "RAN-5G", "TRANSPORTE", "ACCESO",
        }  # fmt: skip

        def rejects(statement: str, exc: type[Exception]) -> None:
            try:
                sql(scratch, statement)
            except exc:
                return
            raise AssertionError(f"accepted: {statement}")

        rejects(
            "INSERT INTO site (name, nemonico) VALUES ('x1', 'ZZ904')", asyncpg.UniqueViolationError
        )
        rejects(
            "INSERT INTO site (name, nemonico) VALUES ('x2', 'bad code')",
            asyncpg.CheckViolationError,
        )
        rejects("INSERT INTO site (name, lat) VALUES ('x3', 91)", asyncpg.CheckViolationError)
        rejects("INSERT INTO site (name, lon) VALUES ('x4', -181)", asyncpg.CheckViolationError)
        rejects(
            "INSERT INTO site (name, tipo) VALUES ('x5', 'NOPE')", asyncpg.ForeignKeyViolationError
        )
        sql(scratch, "INSERT INTO site (name) VALUES ('no-code')")  # a site may lack a nemonico
        sql(scratch, "INSERT INTO site (name) VALUES ('no-code-2')")  # NULLs do not collide
        sql(
            scratch,
            "INSERT INTO site (name, nemonico, tipo, lat, lon) "
            "VALUES ('ok', 'ZZ901', 'RAN-5G', -33.4, -70.6)",
        )

        command.downgrade(cfg, "0013")
        cols = {
            r["column_name"]
            for r in sql(
                scratch,
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'site'",
            )
        }
        assert not cols & {"nemonico", "tipo", "direccion", "comuna"}
        assert sql(scratch, "SELECT count(*) AS n FROM site WHERE name = 'ZZ904'")[0]["n"] == 1
        assert not sql(
            scratch, "SELECT 1 FROM information_schema.tables WHERE table_name = 'pop_type'"
        )
        command.upgrade(cfg, "0014")  # up again works on the data left by the downgrade
    finally:
        sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
