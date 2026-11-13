"""M8: migration 0015 (types RE/POP/NOC/DATACENTER + seeded rules) and the rules page."""

import asyncio

import asyncpg
from alembic import command
from sqlalchemy import text

from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.migrations import alembic_config
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])


def test_migration_0015_adds_types_and_default_rules(settings: Settings) -> None:
    scratch = "ztnms_mig0015"

    async def run_sql(db: str, sql: str) -> list[asyncpg.Record]:
        conn = await asyncpg.connect(
            host=settings.db_host,
            port=settings.db_port,
            user=settings.db_user,
            password=settings.db_password.get_secret_value(),
            database=db,
        )
        try:
            return await conn.fetch(sql)
        finally:
            await conn.close()

    def sql(db: str, text_: str) -> list[asyncpg.Record]:
        return asyncio.run(run_sql(db, text_))

    sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
    sql("postgres", f'CREATE DATABASE "{scratch}"')
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0014")
        sql(scratch, "INSERT INTO pop_type (code, label) VALUES ('RE', 'ya existía') ")  # kept
        command.upgrade(cfg, "0015")
        types = {r["code"]: r["label"] for r in sql(scratch, "SELECT code, label FROM pop_type")}
        assert {"RE", "POP", "NOC", "DATACENTER", "CORE", "ACCESO"} <= set(types)
        assert types["RE"] == "ya existía"  # an existing type is never overwritten
        rules = sql(
            scratch, "SELECT name, strategy, match_vendor FROM nemonico_rule ORDER BY position"
        )
        assert [r["strategy"] for r in rules] == ["last_segment", "last_segment", "column_only"]
        try:
            sql(scratch, "INSERT INTO nemonico_rule (name, strategy) VALUES ('x', 'magic')")
            raise AssertionError("bad strategy accepted")
        except asyncpg.CheckViolationError:
            pass
        command.downgrade(cfg, "0014")
        assert not sql(
            scratch, "SELECT 1 FROM information_schema.tables WHERE table_name='nemonico_rule'"
        )
        assert sql(
            scratch, "SELECT 1 FROM pop_type WHERE code = 'NOC'"
        )  # types stay (may be in use)
    finally:
        sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(text("DELETE FROM nemonico_rule WHERE name LIKE 'tpr-%'"))
            await db.commit()
    finally:
        await engine.dispose()


def test_rules_page_preview_edit_and_permissions(settings: Settings) -> None:
    run(_wipe(settings))
    operator = make_user(settings, UserRole.OPERATOR, tag="rlop")
    viewer = make_user(settings, UserRole.VIEWER, tag="rlvw")
    try:
        with client_for(settings, MODULES) as c:
            login(c, operator)
            page = c.get("/inventory/pops/rules")
            assert page.status_code == 200
            assert "Reglas de extracción del nemónico" in page.text
            assert "solo columna" in page.text  # the seeded PE rule is listed
            prev = c.get(
                "/inventory/pops/rules",
                params={"hostname": "CSG-0000-XX-LUGAR-PCS-ZM982", "vendor": "Ericsson"},
            )
            assert "<strong>ZM982</strong>" in prev.text
            bad = c.get(
                "/inventory/pops/rules",
                params={"hostname": "CSG-0000-XX-LUGAR-ZM982-PCS", "vendor": "Ericsson"},
            )
            assert "NO VÁLIDO" in bad.text
            col = c.get("/inventory/pops/rules", params={"column": "fs792"})
            assert "<strong>FS792</strong>" in col.text

            token = csrf_from(page.text)
            form = {
                "csrf_token": token,
                "name": "tpr-rx",
                "position": "5",
                "enabled": "1",
                "match_vendor": "Cisco",
                "strategy": "regex",
                "separator": "-",
                "segment_from_end": "1",
                "pattern": r"^r-(?P<pop>[a-z]+\d+)",
                "validate_pattern": "^[A-Z]{1,6}[0-9]{1,5}$",
            }
            assert c.post("/inventory/pops/rules", data=form).status_code == 303
            new = c.get(
                "/inventory/pops/rules", params={"hostname": "r-ta226-x", "vendor": "cisco"}
            )
            assert "<strong>TA226</strong>" in new.text
            # an unsafe or broken definition is rejected with the reason
            evil = c.post(
                "/inventory/pops/rules",
                data={**form, "name": "tpr-evil", "validate_pattern": "(a+)+$"},
            )
            assert evil.status_code == 400
            assert "cuantificadores anidados" in evil.text
            broken = c.post("/inventory/pops/rules", data={**form, "name": "tpr-b", "pattern": "("})
            assert broken.status_code == 400
            # edit and delete it
            rule_id = run(_rule_id(settings))
            assert c.get(f"/inventory/pops/rules/{rule_id}").status_code == 200
            edit = c.post("/inventory/pops/rules", data={**form, "id": str(rule_id), "enabled": ""})
            assert edit.status_code == 303
            off = c.get(
                "/inventory/pops/rules", params={"hostname": "r-ta226-x", "vendor": "cisco"}
            )
            assert "SIN NEMÓNICO" in off.text  # disabled: it no longer applies
            assert (
                c.post(
                    f"/inventory/pops/rules/{rule_id}/delete", data={"csrf_token": token}
                ).status_code
                == 303
            )
            assert (
                c.post(
                    "/inventory/pops/rules/99999999/delete", data={"csrf_token": token}
                ).status_code
                == 404
            )

            c.cookies.clear()
            csrf_v = login(c, viewer)
            assert c.get("/inventory/pops/rules").status_code == 200  # viewers read
            assert c.get("/inventory/pops/rules/1").status_code == 403
            assert (
                c.post("/inventory/pops/rules", data={**form, "csrf_token": csrf_v}).status_code
                == 403
            )
    finally:
        cleanup(settings)
        run(_wipe(settings))


async def _rule_id(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            row = (
                await db.execute(text("SELECT id FROM nemonico_rule WHERE name = 'tpr-rx'"))
            ).one()
            return int(row[0])
    finally:
        await engine.dispose()
