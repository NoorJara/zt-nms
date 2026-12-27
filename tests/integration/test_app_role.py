"""The services' database role (audit 2026-12-18, M4) and the change of the secret key (B5)."""

from __future__ import annotations

import os
import secrets
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from ztnms.core import audit, db_roles, series
from ztnms.core.config import Settings
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.key_rotation import rotate
from ztnms.modules.datasources import service as datasources

pytestmark = pytest.mark.skipif(
    bool(os.environ.get("ZTNMS_TEST_AS_APP")), reason="needs the owner to create the role"
)

ROLE = f"ztnms_test_{uuid4().hex[:10]}"  # never one that was already there


@pytest.fixture
async def app_engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    owner = create_engine(settings, pool_size=1)
    password = secrets.token_urlsafe(24) + "'%\"\\"  # quoting is the server's work
    await db_roles.ensure_app_role(owner, ROLE, password)
    await db_roles.ensure_app_role(owner, ROLE, password)  # idempotent
    engine = create_engine(
        settings.model_copy(
            update={"db_user": ROLE, "db_password": type(settings.db_password)(password)}
        ),
        pool_size=1,
    )
    yield engine
    await engine.dispose()
    async with owner.begin() as conn:
        await conn.exec_driver_sql(f"DROP OWNED BY {ROLE}")
        await conn.exec_driver_sql(f"DROP ROLE {ROLE}")
    await owner.dispose()


async def test_the_services_role_writes_rows_and_nothing_else(app_engine: AsyncEngine) -> None:
    factory = create_session_factory(app_engine)
    async with factory() as db:
        assert not (
            await db.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user"))
        ).scalar_one()
        await audit.record(db, audit.SYSTEM, "test.role", summary="written by the services")
        assert not await db_roles.owns(db, "sample")
        await series.apply_policies(db, 30, 365)  # not the owner: skipped, not an error
        await db.commit()
    for sql in (
        "DELETE FROM audit_log",
        "UPDATE audit_log SET summary = 'x'",
        "SET ztnms.audit_purge = 'on'; DELETE FROM audit_log",
        "ALTER TABLE audit_log DISABLE TRIGGER ALL",
        "DROP TABLE node",
        "CREATE TABLE intruder (a int)",
        "SELECT ztnms_audit_purge(29)",
        "COPY node TO PROGRAM 'true'",
        "UPDATE backup_run SET status = 'ok'",
        "DELETE FROM backup_run",
        "SELECT setval('audit_log_id_seq', 1)",  # A5-02: the sequences cannot be moved
        "SELECT setval(pg_get_serial_sequence('backup_run', 'id'), 1)",
        "INSERT INTO backup_run (kind, status, filename) VALUES ('manual', 'ok', 'x.dump')",
    ):
        async with factory() as db:
            with pytest.raises(DBAPIError):
                await db.execute(text(sql))
    async with factory() as db:  # asking for a backup is allowed
        await db.execute(
            text("INSERT INTO backup_run (kind, status) VALUES ('manual', 'requested')")
        )
        await db.rollback()
    async with factory() as db:
        assert await audit.purge(db, 30) >= 0  # the shortest retention is accepted
        await db.rollback()
    async with factory() as db:
        assert await audit.purge(db, 36500) == 0  # through the function
        await db.commit()


async def test_a_role_that_already_exists_is_not_taken_over(settings: Settings) -> None:
    owner = create_engine(settings, pool_size=1)
    foreign = f"{ROLE}_foreign"
    async with owner.begin() as conn:
        await conn.exec_driver_sql(f"CREATE ROLE {foreign}")
    try:
        with pytest.raises(db_roles.RoleError):
            await db_roles.ensure_app_role(owner, foreign, "a-password-123")
    finally:
        async with owner.begin() as conn:
            await conn.exec_driver_sql(f"DROP ROLE {foreign}")
        await owner.dispose()


async def test_the_key_can_be_changed_all_or_nothing(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    old, new = SecretBox(settings.secret_key), SecretBox(_key())
    async with create_session_factory(engine)() as db:  # rolled back: nothing changes
        await db.execute(text("DELETE FROM snmp_credential WHERE name = 'rotate-me'"))
        await db.execute(
            text(
                "INSERT INTO snmp_credential (name, version, secret_enc) "
                "VALUES ('rotate-me', 'v2c', :s)"
            ),
            {"s": old.encrypt('{"community": "x"}')},
        )
        sealed = datasources._seal(old, "bolt://h:7687", "pw")
        moved = datasources.reseal(old, new, sealed)
        assert new.decrypt(moved).startswith("zt-bound-v2:")
        with pytest.raises(CryptoError):
            await rotate(db, SecretBox(_key()), new, datasources.reseal)  # the wrong old key: stop
        await db.rollback()
    await engine.dispose()


def _key() -> str:
    from ztnms.core.crypto import generate_key

    return generate_key()


async def test_the_services_role_can_read_the_state_of_the_purge(
    settings: Settings, app_engine: AsyncEngine
) -> None:
    """Self-health runs as the services' role: it must see the retention jobs and chunks (known
    ones here), or it would say nothing when the purge stops."""
    from ztnms.modules.selfhealth import metrics

    owner = create_engine(settings, pool_size=1)
    paused: list[int] = []
    try:
        async with create_session_factory(owner)() as db:
            await series.apply_policies(db, settings.retention_raw_days, settings.retention_1h_days)
            await db.execute(
                text(
                    "SELECT add_retention_policy('alert_event', "
                    "CAST(:d AS interval), if_not_exists => true)"
                ),
                {"d": timedelta(days=settings.alert_retention_days)},
            )
            # the scheduler must not purge the old row before the services' role reads it; only
            # the jobs this test itself switches off are switched on again afterwards
            paused = [
                row[0]
                for row in await db.execute(
                    text(
                        "SELECT job_id FROM timescaledb_information.jobs "
                        "WHERE proc_name = 'policy_retention' AND hypertable_name = 'sample' "
                        "AND hypertable_schema = current_schema() AND scheduled"
                    )
                )
            ]
            await db.execute(
                text("SELECT alter_job(j, scheduled => false) FROM unnest(CAST(:ids AS int[])) j"),
                {"ids": paused},
            )
            await db.execute(
                text(
                    "INSERT INTO sample (time, item_id, value) "
                    "VALUES (now() - interval '200 days', 1, 1)"
                )
            )
            await db.commit()
        async with create_session_factory(app_engine)() as db:
            read = await metrics.gather_retention(db, settings)
            await db.commit()
    finally:
        async with create_session_factory(owner)() as db:
            await db.execute(
                text("DELETE FROM app_setting WHERE key = :k"), {"k": metrics.JOB_SEEN_KEY}
            )
            await db.execute(
                text("SELECT drop_chunks('sample', older_than => now() - interval '29 days')")
            )
            await db.execute(
                text("SELECT alter_job(j, scheduled => true) FROM unnest(CAST(:ids AS int[])) j"),
                {"ids": paused},
            )
            await db.commit()
        await owner.dispose()
    assert read["system.storage.retention_readable"][0] == 1
    assert read["system.storage.retention_lag_d"][0] > 100  # the chunk it was given
    assert read["system.storage.policy_missing"][0] == 0  # it sees every expected job
    assert "system.storage.policy_idle_h" in read
