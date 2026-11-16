# ruff: noqa: E501
"""Migration 0029 (audit #8): batch rules get a draft flag and are unique per batch, metric,
severity and operator; older duplicates are reduced to the newest one; reversible."""

import asyncio

import asyncpg
from alembic import command

from ztnms.core.config import Settings
from ztnms.core.migrations import alembic_config


def test_alert_rule_draft_migration_up_and_down(settings: Settings) -> None:
    scratch = "ztnms_mig0029"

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

    rule = (
        "INSERT INTO alert_rule (name, metric_key, scope_kind, scope_value, op, trigger, severity)"
        " VALUES ('{n}', 'cpu.usage', 'lote', 'b1', 'gt', {t}, 'warning')"
    )
    sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
    sql("postgres", f'CREATE DATABASE "{scratch}"')
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0028")
        for n, t in (("old", 60), ("new", 70)):  # the same batch rule twice (what the bug allowed)
            sql(scratch, rule.format(n=n, t=t))
        sql(
            scratch,
            "INSERT INTO alert_rule (name, metric_key, op, trigger, severity) VALUES ('g', 'cpu.usage', 'gt', 90, 'warning')",
        )
        command.upgrade(cfg, "0029")
        rows = sql(scratch, "SELECT name, draft FROM alert_rule ORDER BY id")
        assert [r["name"] for r in rows] == ["new", "g"]  # the newest duplicate stayed
        assert [r["draft"] for r in rows] == [
            False,
            False,
        ]  # nothing already in force became a draft
        try:
            sql(scratch, rule.format(n="dup", t=1))
            raised = False
        except asyncpg.UniqueViolationError:
            raised = True
        assert raised
        # another severity is another rule; global rules are not constrained by the index
        sql(scratch, rule.format(n="x", t=2).replace("'warning'", "'critical'"))
        sql(
            scratch,
            "INSERT INTO alert_rule (name, metric_key, op, trigger, severity) VALUES ('g2', 'cpu.usage', 'gt', 91, 'warning')",
        )
        command.downgrade(cfg, "0028")
        assert sql(scratch, "SELECT count(*) AS n FROM alert_rule")[0]["n"] == 4
    finally:
        sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
