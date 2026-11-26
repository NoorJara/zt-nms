# ruff: noqa: E501
"""Migration 0031: ``oid_probe.created_at`` becomes NOT NULL (with its default) on databases that ran
the first, nullable form of 0030, keeping their rows; a clean installation already has it; running it
again changes nothing."""

import asyncio

import asyncpg
from alembic import command
from alembic.script import ScriptDirectory

from ztnms.core.config import Settings
from ztnms.core.migrations import alembic_config

COLUMN = "SELECT is_nullable, column_default FROM information_schema.columns WHERE table_name = 'oid_probe' AND column_name = 'created_at'"


def _sql(settings: Settings, db: str, text: str) -> list[asyncpg.Record]:
    async def go() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(
            host=settings.db_host, port=settings.db_port, user=settings.db_user,
            password=settings.db_password.get_secret_value(), database=db,
        )  # fmt: skip
        try:
            return await conn.fetch(text)
        finally:
            await conn.close()

    return asyncio.run(go())


def _fresh(settings: Settings, name: str) -> None:
    _sql(settings, "postgres", f'DROP DATABASE IF EXISTS "{name}"')
    _sql(settings, "postgres", f'CREATE DATABASE "{name}"')


def test_the_head_includes_0032_and_a_clean_installation_has_the_final_schema(
    settings: Settings,
) -> None:
    scratch = "ztnms_mig0031_clean"
    _fresh(settings, scratch)
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "heads")
        row = _sql(settings, scratch, COLUMN)[0]
        assert row["is_nullable"] == "NO"
        assert "now()" in str(row["column_default"])
        _sql(
            settings,
            scratch,
            "INSERT INTO oid_probe (name, oid, value_type, interval_s) VALUES ('p', '1.3.6.1.2.1.1.3.0', 'gauge', 60)",
        )  # the default fills it
        assert (
            _sql(settings, scratch, "SELECT created_at IS NOT NULL AS ok FROM oid_probe")[0]["ok"]
            is True
        )
        # the chain only grows: 0032 is an ancestor of whatever the core head is today
        script = ScriptDirectory.from_config(cfg)
        ancestors = {rev.revision for rev in script.walk_revisions()}
        assert "0032" in ancestors
        assert any(h.isdigit() and int(h) >= 32 for h in script.get_heads())
    finally:
        _sql(settings, "postgres", f'DROP DATABASE IF EXISTS "{scratch}"')


def test_a_database_with_the_first_form_of_0030_is_brought_to_the_final_schema_keeping_its_rows(
    settings: Settings,
) -> None:
    scratch = "ztnms_mig0031_old"
    _fresh(settings, scratch)
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0030")
        # the schema the first form of 0030 left: created_at nullable
        _sql(settings, scratch, "ALTER TABLE oid_probe ALTER COLUMN created_at DROP NOT NULL")
        assert _sql(settings, scratch, COLUMN)[0]["is_nullable"] == "YES"
        ins = "INSERT INTO oid_probe (name, oid, value_type, interval_s, created_at, started_at, finished_at) VALUES ('{n}', '1.3.6.1.2.1.1.3.0', 'gauge', 60, {c}, {s}, {f})"
        _sql(
            settings,
            scratch,
            ins.format(
                n="started", c="NULL", s="'2026-11-01 10:00:00+00'", f="'2026-11-01 10:05:00+00'"
            ),
        )
        _sql(
            settings,
            scratch,
            ins.format(n="finished-only", c="NULL", s="NULL", f="'2026-11-02 08:00:00+00'"),
        )
        _sql(settings, scratch, ins.format(n="nothing", c="NULL", s="NULL", f="NULL"))
        _sql(
            settings,
            scratch,
            ins.format(n="dated", c="'2026-10-15 09:00:00+00'", s="NULL", f="NULL"),
        )
        command.upgrade(cfg, "0031")
        row = _sql(settings, scratch, COLUMN)[0]
        assert row["is_nullable"] == "NO"
        assert "now()" in str(row["column_default"])
        got = {
            r["name"]: r["created_at"].isoformat()
            for r in _sql(settings, scratch, "SELECT name, created_at FROM oid_probe")
        }
        assert got["started"].startswith("2026-11-01T10:00:00")  # the first date the row records
        assert got["finished-only"].startswith("2026-11-02T08:00:00")
        assert got["dated"].startswith("2026-10-15T09:00:00")  # a date it already had is untouched
        assert got["nothing"].startswith("20")  # now
        assert len(got) == 4  # no row lost
        # idempotent: again, and down then up, change nothing
        command.upgrade(cfg, "heads")
        command.downgrade(cfg, "0030")
        assert _sql(settings, scratch, COLUMN)[0]["is_nullable"] == "NO"
        command.upgrade(cfg, "heads")
        assert _sql(settings, scratch, "SELECT count(*) AS n FROM oid_probe")[0]["n"] == 4
    finally:
        _sql(settings, "postgres", f'DROP DATABASE IF EXISTS "{scratch}"')


def test_migration_0032_moves_the_given_name_to_display_name_and_is_idempotent(
    settings: Settings,
) -> None:
    scratch = "ztnms_mig0032"
    _fresh(settings, scratch)
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0031")
        _sql(settings, scratch, "INSERT INTO site (name) VALUES ('s')")
        node = "INSERT INTO node (site_id, mgmt_ip, role, status, attrs, display_name) VALUES ((SELECT id FROM site LIMIT 1), '{ip}', 'otro', 'new', '{attrs}', {dn})"
        _sql(
            settings,
            scratch,
            node.format(ip="198.18.0.1", attrs='{"given_name": "NOMBRE-IMPORTADO"}', dn="NULL"),
        )
        _sql(
            settings,
            scratch,
            node.format(ip="198.18.0.2", attrs='{"given_name": "no-pisa"}', dn="'DEL-OPERADOR'"),
        )
        _sql(settings, scratch, node.format(ip="198.18.0.3", attrs="{}", dn="NULL"))
        command.upgrade(cfg, "0032")
        got = {
            str(r["ip"]): (r["display_name"], "given_name" in r["attrs"])
            for r in _sql(
                settings,
                scratch,
                "SELECT host(mgmt_ip) AS ip, display_name, attrs::jsonb AS attrs FROM node",
            )
        }
        assert got == {
            "198.18.0.1": ("NOMBRE-IMPORTADO", False),
            "198.18.0.2": ("DEL-OPERADOR", False),
            "198.18.0.3": (None, False),
        }
        command.upgrade(cfg, "heads")  # again: nothing changes
        assert len(_sql(settings, scratch, "SELECT 1 FROM node")) == 3
    finally:
        _sql(settings, "postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
