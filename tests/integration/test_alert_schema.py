"""M7: migration 0013 (alert rules, alerts, labels, append-only event hypertable) is reversible and
enforces the invariants the rest of the code relies on."""

import asyncio

import asyncpg
from alembic import command

from ztnms.core.config import Settings
from ztnms.core.migrations import alembic_config


def test_alert_schema_up_down_and_constraints(settings: Settings) -> None:
    scratch = "ztnms_mig0013"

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
        tables = {
            r["hypertable_name"]
            for r in sql(scratch, "SELECT hypertable_name FROM timescaledb_information.hypertables")
        }
        assert "alert_event" in tables
        ins = (
            "INSERT INTO alert (dedup_key, source, severity, title) "
            "VALUES ($1, 'rule', 'warning', 't') RETURNING id"
        )
        a = sql(scratch, ins, "k1")[0]["id"]
        # a second OPEN alert with the same key is impossible (engine and trapd cannot double-open)
        try:
            sql(scratch, ins, "k1")
            raise AssertionError("duplicate open alert accepted")
        except asyncpg.UniqueViolationError:
            pass
        sql(scratch, "UPDATE alert SET state = 'resolved' WHERE id = $1", a)
        assert sql(scratch, ins, "k1")  # after resolving, the same key can open again
        for bad in (
            "INSERT INTO alert (dedup_key, source, severity, title, state) "
            "VALUES ('x', 'rule', 'warning', 't', 'weird')",
            "INSERT INTO alert (dedup_key, source, severity, title) "
            "VALUES ('y', 'rule', 'urgent', 't')",
            "INSERT INTO alert_rule (name, metric_key, op, severity) "
            "VALUES ('r', 'cpu.usage', 'between', 'warning')",
        ):
            try:
                sql(scratch, bad)
                raise AssertionError(f"accepted: {bad}")
            except asyncpg.CheckViolationError:
                pass
        sql(
            scratch,
            "INSERT INTO alert_event (alert_id, kind, message) VALUES ($1, 'opened', 'm')",
            a,
        )
        assert sql(scratch, "SELECT count(*) AS n FROM alert_event")[0]["n"] == 1
        # deleting an alert removes its labels but keeps the event log
        sql(scratch, "INSERT INTO alert_label (alert_id, kind, author) VALUES ($1, 'ack', 'u')", a)
        sql(scratch, "DELETE FROM alert WHERE id = $1", a)
        assert sql(scratch, "SELECT count(*) AS n FROM alert_label")[0]["n"] == 0
        assert sql(scratch, "SELECT count(*) AS n FROM alert_event")[0]["n"] == 1
        command.downgrade(cfg, "0012")
        left = sql(
            scratch,
            "SELECT to_regclass('alert') AS a, to_regclass('alert_event') AS e, "
            "to_regclass('alert_rule') AS r",
        )[0]
        assert (left["a"], left["e"], left["r"]) == (None, None, None)
    finally:
        sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
