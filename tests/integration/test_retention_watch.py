# ruff: noqa: S603, S607
"""The automatic purge of the series runs on a clean database, and self-health tells when it does
not (a server that never purges grows without limit; found in development on 2026-12-22, when 24
databases shared the 16 background workers of TimescaleDB and no retention job ever ran)."""

from __future__ import annotations

import asyncio
import secrets
import subprocess

import pytest
from sqlalchemy import text

from ztnms.core import series
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.migrations import upgrade
from ztnms.core.modules import load_modules
from ztnms.modules.selfhealth import health, metrics, notices


def _psql(settings: Settings, db: str, sql: str) -> None:
    r = subprocess.run(
        ["docker", "exec", "zt-db", "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1",
         "-U", settings.db_user, "-d", db, "-c", sql],
        capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr


def test_the_purge_runs_on_a_clean_database_and_the_watch_sees_it(settings: Settings) -> None:
    scratch = f"ztnms_test_purge_{secrets.token_hex(3)}"
    _psql(settings, "postgres", f'CREATE DATABASE "{scratch}"')
    clean = settings.model_copy(update={"db_name": scratch})
    try:
        upgrade(clean, load_modules(list(settings.module_names)))
        asyncio.run(_scenario(clean))
    finally:
        _psql(settings, "postgres", f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)')


async def _scenario(clean: Settings) -> None:
    engine = create_engine(clean, pool_size=1)
    factory = create_session_factory(engine)

    async def read() -> metrics.Metrics:
        async with factory() as db:
            got = await metrics.gather_retention(db, clean)
            await db.commit()
        return got

    async def sql(statement: str, **params: object) -> None:
        async with factory() as db:
            await db.execute(text(statement), params)
            await db.commit()

    try:
        await sql(
            "INSERT INTO sample (time, item_id, value) VALUES "
            "(now() - interval '100 days', 1, 1), (now(), 1, 2)"
        )
        await sql(
            "SELECT add_retention_policy('alert_event', INTERVAL '365 days', if_not_exists => true)"
        )
        async with factory() as db:
            await series.apply_policies(db, 30, 365)
            await db.commit()
        # no scheduler in this scenario: nothing runs unless the test runs it
        await sql("SELECT alter_job(job_id, scheduled => false) FROM timescaledb_information.jobs "
                  "WHERE proc_name LIKE 'policy_%' AND hypertable_name IS NOT NULL")  # fmt: skip

        # 1. expired data is there and nothing has purged it yet; every expected job exists
        before = await read()
        assert before["system.storage.retention_readable"][0] == 1
        assert before["system.storage.policy_missing"][0] == 0
        assert before["system.storage.retention_lag_d"][0] > 60
        assert health.retention_problem(_short(before)) is not None

        # 2. the job the scheduler would run, run by hand
        async with factory() as db:
            job = (
                await db.execute(
                    text(
                        "SELECT job_id FROM timescaledb_information.jobs WHERE "
                        "proc_name = 'policy_retention' AND hypertable_name = 'sample'"
                    )
                )
            ).scalar_one()
            await db.execute(text(f"CALL run_job({int(job)})"))
            await db.commit()
        async with factory() as db:
            rows = (await db.execute(text("SELECT count(*) FROM sample"))).scalar_one()
        after = await read()
        assert rows == 1  # the old chunk went, the recent one stayed
        assert after["system.storage.retention_lag_d"][0] == 0

        # 3. jobs that never finished a run are counted from the first time they were seen,
        #    each on its own: recreating one policy does not give the others a fresh start
        assert health.retention_problem(_short(after)) is None
        await sql(
            "UPDATE app_setting SET value = (SELECT jsonb_object_agg(k, to_jsonb((now() - "
            "interval '5 days')::text)) FROM jsonb_object_keys(value) k) WHERE key = :k",
            k=metrics.JOB_SEEN_KEY,
        )
        await sql("SELECT remove_retention_policy('alert_event')")
        await sql("SELECT add_retention_policy('alert_event', INTERVAL '365 days')")
        stale = await read()
        assert stale["system.storage.policy_idle_h"][0] > 100
        problem = health.retention_problem(_short(stale))
        assert problem is not None
        assert "sin ejecutarse" in problem
        assert health.judge("storage", _short(stale))[0] == "degraded"

        # 4. a job that started and never finished has last_successful_finish = -infinity:
        #    it counts as never, and the other reading is not lost
        async with factory() as db:  # the refresh job ran when it was created: it has a row
            job = (
                await db.execute(
                    text(
                        "SELECT job_id FROM timescaledb_information.jobs "
                        "WHERE proc_name = 'policy_refresh_continuous_aggregate'"
                    )
                )
            ).scalar_one()
        # a job that started and never finished, as the scheduler records it
        await sql("DELETE FROM _timescaledb_internal.bgw_job_stat WHERE job_id = :j", j=job)
        await sql(
            "INSERT INTO _timescaledb_internal.bgw_job_stat (job_id, last_start, last_finish, "
            "next_start, last_successful_finish, last_run_success, total_runs, total_duration, "
            "total_duration_failures, total_successes, total_failures, total_crashes, "
            "consecutive_failures, consecutive_crashes) VALUES (:j, now(), '-infinity', "
            "now() + interval '1 day', '-infinity', false, 1, interval '0', interval '0', "
            "0, 1, 0, 1, 0)",
            j=job,
        )
        async with factory() as db:  # the premise: the catalog really shows -infinity
            shown = await db.scalar(
                text("SELECT last_successful_finish::text FROM timescaledb_information.job_stats "
                     "WHERE job_id = :j"), {"j": job})  # fmt: skip
        assert shown == "-infinity"
        infinite = await read()
        assert infinite["system.storage.retention_readable"][0] == 1
        assert infinite["system.storage.retention_lag_d"][0] == 0
        assert infinite["system.storage.policy_idle_h"][0] > 0

        # 5. a job that is gone is told, also compression and refresh
        await sql(
            "SELECT delete_job(job_id) FROM timescaledb_information.jobs "
            "WHERE proc_name = 'policy_compression'"
        )
        gone = await read()
        assert gone["system.storage.policy_missing"][0] == 1
        problem = health.retention_problem(_short(gone))
        assert problem is not None
        assert "faltan 1" in problem

        # 6. a reading that fails is told and does not take the other one with it
        original = metrics._retention_lag_d

        async def broken(db: object, settings: Settings) -> float:
            raise RuntimeError("catalog not readable")

        metrics._retention_lag_d = broken  # type: ignore[assignment]
        try:
            unreadable = await read()
        finally:
            metrics._retention_lag_d = original  # type: ignore[assignment]
        assert unreadable["system.storage.retention_readable"][0] == 0
        assert "system.storage.retention_lag_d" not in unreadable
        assert "system.storage.policy_idle_h" in unreadable
        problem = health.retention_problem(_short(unreadable))
        assert problem is not None
        assert "no se pudo leer" in problem
    finally:
        await engine.dispose()


def test_a_failed_reading_never_closes_an_open_notice() -> None:
    notice = next(n for n in notices.NOTICES if n.kind == "system.storage.retention")
    disk = {"system.storage.disk_free_pct": 50.0}
    bad = {**disk, "system.storage.retention_lag_d": 5.0, "system.storage.retention_readable": 1.0}
    unreadable = {**disk, "system.storage.retention_readable": 0.0}
    healthy = {
        **disk,
        "system.storage.retention_lag_d": 0.0,
        "system.storage.retention_readable": 1.0,
    }
    assert notice.active(bad) is True
    assert notice.active(unreadable) is True  # still a problem: nobody proved the recovery
    assert notice.active(healthy) is False
    assert notice.active(disk) is None  # an older collector did not report it: unknown


def _short(values: metrics.Metrics) -> dict[str, float]:
    return {k.removeprefix("system.storage."): v for k, (v, _u) in values.items()}


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"retention_lag_d": 5.0}, "datos vencidos"),
        ({"policy_idle_h": 60.0}, "sin ejecutarse"),
        ({"retention_lag_d": 2.004}, "datos vencidos"),  # a hair over the limit is over it
        ({"policy_idle_h": 48.04}, "sin ejecutarse"),
        ({"policy_missing": 2.0}, "faltan 2"),
        ({"retention_readable": 0.0}, "no se pudo leer"),
    ],
)
def test_each_failure_of_the_purge_is_told(change: dict[str, float], said: str) -> None:
    problem = health.retention_problem(change)
    assert problem is not None
    assert said in problem
    assert health.judge("storage", {"disk_free_pct": 50.0, **change})[0] == "degraded"


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"retention_lag_d": 0.0, "retention_readable": 1.0, "policy_missing": 0.0},
        {"retention_lag_d": 1.4, "policy_idle_h": 20.0},
        {"retention_lag_d": 2.0, "policy_idle_h": 48.0},  # the limits themselves are fine
    ],
)
def test_a_healthy_purge_or_no_reading_is_not_a_problem(values: dict[str, float]) -> None:
    assert health.retention_problem(values) is None
    assert health.judge("storage", {"disk_free_pct": 50.0, **values})[0] == "ok"
