# ruff: noqa: S603, S607
"""The automatic purge of the series runs on a clean database, and self-health tells when it does
not (a server that never purges grows without limit; found in development on 2026-12-22, when 24
databases shared the 16 background workers of TimescaleDB and no retention job ever ran)."""

from __future__ import annotations

import asyncio
import secrets
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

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

    async def pause_policies(*, apply: bool = False) -> None:
        """(Re)apply the policies and pause every policy job in the same transaction: the
        scheduler never sees a live job, so nothing is purged unless the test runs it."""
        async with factory() as db:
            if apply:
                await series.ensure_policy(db, "retention", "alert_event", timedelta(days=365))
                await series.apply_policies(db, 30, 365)
            await db.execute(
                text(
                    "SELECT alter_job(job_id, scheduled => false) "
                    "FROM timescaledb_information.jobs "
                    "WHERE proc_name LIKE 'policy_%' AND hypertable_name IS NOT NULL"
                )
            )
            await db.commit()

    async def job_ids() -> dict[tuple[str, str], int]:
        async with factory() as db:
            rows = await db.execute(
                text(
                    "SELECT proc_name, hypertable_name, job_id FROM timescaledb_information.jobs "
                    "WHERE proc_name LIKE 'policy_%' AND hypertable_name IS NOT NULL"
                )
            )
            return {(p, n): j for p, n, j in rows.all()}

    async def age(job: int, interval: timedelta) -> None:
        """Set when the check first saw a job (a negative interval: in the future)."""
        await sql(
            "UPDATE app_setting SET value = jsonb_set(value, ARRAY[CAST(:j AS text)], "
            "to_jsonb((now() - CAST(:i AS interval))::text)) WHERE key = :k",
            j=str(job),
            i=interval,
            k=metrics.JOB_SEEN_KEY,
        )

    try:
        await sql(
            "INSERT INTO sample (time, item_id, value) VALUES "
            "(now() - interval '100 days', 1, 1), (now(), 1, 2)"
        )
        await pause_policies(apply=True)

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
        # the test keeps every job paused, and that is told, but nothing else is wrong
        assert after["system.storage.policy_altered"][0] == 6
        assert "pausados" in (health.retention_problem(_short(after)) or "")
        assert health.retention_problem({**_short(after), "policy_altered": 0.0}) is None
        await sql(
            "UPDATE app_setting SET value = (SELECT jsonb_object_agg(k, to_jsonb((now() - "
            "interval '5 days')::text)) FROM jsonb_object_keys(value) k) WHERE key = :k",
            k=metrics.JOB_SEEN_KEY,
        )
        async with factory() as db:  # the events policy replaced, paused before it can run
            await db.execute(text("SELECT remove_retention_policy('alert_event')"))
            await db.execute(
                text("SELECT add_retention_policy('alert_event', INTERVAL '365 days')")
            )
            await db.execute(
                text(
                    "SELECT alter_job(job_id, scheduled => false) "
                    "FROM timescaledb_information.jobs "
                    "WHERE proc_name = 'policy_retention' AND hypertable_name = 'alert_event'"
                )
            )
            await db.commit()
        stale = await read()
        assert stale["system.storage.policy_idle_h"][0] > 100
        problem = health.retention_problem({**_short(stale), "policy_altered": 0.0})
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

        # 5. jobs that are gone are told (compression and refresh too), and `ztnms migrate`
        #    (apply_policies) brings them back; applying again changes nothing
        await sql(
            "SELECT delete_job(job_id) FROM timescaledb_information.jobs WHERE proc_name IN "
            "('policy_compression', 'policy_refresh_continuous_aggregate')"
        )
        gone = await read()
        assert gone["system.storage.policy_missing"][0] == 2
        problem = health.retention_problem(_short(gone))
        assert problem is not None
        assert "faltan 2" in problem
        await pause_policies(apply=True)
        repaired = await read()
        assert repaired["system.storage.policy_missing"][0] == 0
        ids = await job_ids()
        await pause_policies(apply=True)  # idempotent: the same jobs, none replaced
        assert await job_ids() == ids

        # 5b. a job of a module that is switched off does not count, even stopped for long
        await read()  # every job has its reference now
        await sql(  # all of them from now (step 3 aged them)
            "UPDATE app_setting SET value = (SELECT jsonb_object_agg(k, to_jsonb(now()::text)) "
            "FROM jsonb_object_keys(value) k) WHERE key = :k",
            k=metrics.JOB_SEEN_KEY,
        )
        await age(ids[("policy_retention", "alert_event")], timedelta(days=5))
        assert (await read())["system.storage.policy_idle_h"][0] > 100
        no_alerting = clean.model_copy(update={"modules": "about,poller"})
        async with factory() as db:
            quiet = await metrics.gather_retention(db, no_alerting)
            await db.commit()
        assert quiet["system.storage.policy_idle_h"][0] < 1
        assert quiet["system.storage.policy_missing"][0] == 0

        # 5c. a first-seen date in the future (the services' role can write it) hides nothing:
        #     it is replaced by now, and from then on the job ages normally
        compression = ids[("policy_compression", "sample")]
        await age(compression, timedelta(days=-30))
        await age(ids[("policy_retention", "alert_event")], timedelta())
        await read()
        async with factory() as db:
            stored = (
                await db.execute(
                    text("SELECT value ->> CAST(:j AS text) FROM app_setting WHERE key = :k"),
                    {"j": str(compression), "k": metrics.JOB_SEEN_KEY},
                )
            ).scalar_one()
        assert datetime.fromisoformat(stored) <= datetime.now(UTC)
        # R3-02: it is not a fresh start (rewriting it again and again would keep a stopped job
        # at zero hours forever): it counts as a problem until a finished run says otherwise
        for _ in range(3):
            await age(compression, timedelta(days=-30))
            suspect = await read()
            assert suspect["system.storage.policy_idle_h"][0] > health.POLICY_IDLE_H
        assert "sin ejecutarse" in (
            health.retention_problem({**_short(suspect), "policy_altered": 0.0}) or ""
        )
        await age(compression, timedelta(days=5))
        assert (await read())["system.storage.policy_idle_h"][0] > 100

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

        # 6b. R3-03 (option B): a paused job, or a refresh with another window, is told and
        #     left as the operator has it; zt-nms does not change it
        await sql(
            "SELECT alter_job(job_id, scheduled => true) FROM timescaledb_information.jobs "
            "WHERE proc_name LIKE 'policy_%' AND hypertable_name IS NOT NULL"
        )
        assert (await read())["system.storage.policy_altered"][0] == 0
        refresh = ids[("policy_refresh_continuous_aggregate", "sample_1h")]
        await sql(
            "SELECT alter_job(CAST(:j AS int), config => "
            "jsonb_set(config, '{start_offset}', '\"10 days\"')) "
            "FROM timescaledb_information.jobs WHERE job_id = :j",
            j=refresh,
        )
        assert (await read())["system.storage.policy_altered"][0] == 1
        async with factory() as db:
            assert not await series.ensure_policy(db, "retention", "sample", timedelta(days=30))
            await series.ensure_refresh_policy(db)
            await db.commit()
        assert (await read())["system.storage.policy_altered"][0] == 1  # still as it was left
        await sql(
            "SELECT alter_job(job_id, scheduled => false) FROM timescaledb_information.jobs "
            "WHERE proc_name LIKE 'policy_%' AND hypertable_name IS NOT NULL"
        )

        # 6c. R5-04: more ways to be altered, and what stays as it was left (all jobs paused here)
        def altered_of(got: metrics.Metrics) -> float:
            return got["system.storage.policy_altered"][0]

        async def refresh_job() -> tuple[object, ...]:
            async with factory() as db:
                row = await db.execute(
                    text(
                        "SELECT job_id, scheduled, config FROM timescaledb_information.jobs "
                        "WHERE proc_name = 'policy_refresh_continuous_aggregate'"
                    )
                )
                return tuple(row.one())

        async def set_refresh(**offsets: str) -> None:
            for key, value in offsets.items():
                await sql(
                    "SELECT alter_job(job_id, config => jsonb_set(config, ARRAY[CAST(:k AS text)], "
                    "to_jsonb(CAST(:v AS text)))) FROM timescaledb_information.jobs "
                    "WHERE proc_name = 'policy_refresh_continuous_aggregate'",
                    k=key,
                    v=value,
                )

        await set_refresh(start_offset="3 days", end_offset="1 hour")
        every = altered_of(await read())  # all of them paused, the refresh among them
        await set_refresh(end_offset="2 hours")  # only the end moved, and it is paused too
        assert altered_of(await read()) == every  # counted once, not twice
        await sql(
            "SELECT alter_job(job_id, scheduled => true) FROM timescaledb_information.jobs "
            "WHERE proc_name = 'policy_refresh_continuous_aggregate'"
        )
        assert altered_of(await read()) == every - 1 + 1  # live, but its end is not the original
        await sql(
            "SELECT alter_job(job_id, scheduled => false) FROM timescaledb_information.jobs "
            "WHERE proc_name = 'policy_refresh_continuous_aggregate'"
        )
        before = await refresh_job()
        async with factory() as db:
            await series.ensure_refresh_policy(db)
            await db.commit()
        assert await refresh_job() == before  # id, pause and both offsets as left
        async with factory() as db:  # alerting off: the events job is nobody's business
            off = await metrics.gather_retention(db, no_alerting)
            await db.commit()
        assert altered_of(off) == every - 1
        # a window that cannot be read as an interval is altered, and the rest is still read
        # R6-01: the job must be live, or it is not even looked at; its next run is put a day
        # away so the scheduler does not run the broken configuration during the test
        await sql(
            "SELECT alter_job(job_id, scheduled => true, next_start => now() + interval '1 day') "
            "FROM timescaledb_information.jobs "
            "WHERE proc_name = 'policy_refresh_continuous_aggregate'"
        )
        # (alter_job refuses such a value, so it is written in the catalog table itself)
        await sql(
            "UPDATE _timescaledb_config.bgw_job SET config = jsonb_set(config, '{start_offset}', "
            "'\"not an interval\"') WHERE proc_name = 'policy_refresh_continuous_aggregate'"
        )
        broken_window = await read()
        assert broken_window["system.storage.retention_readable"][0] == 1
        assert "system.storage.policy_idle_h" in broken_window
        assert altered_of(broken_window) == every - 1 + 1  # live, and not what it should be
        assert broken_window["system.storage.policy_missing"][0] == 0
        assert broken_window["system.storage.retention_lag_d"][0] >= 0
        await set_refresh(start_offset="3 days", end_offset="1 hour")
        await sql(
            "SELECT alter_job(job_id, scheduled => false) FROM timescaledb_information.jobs "
            "WHERE proc_name = 'policy_refresh_continuous_aggregate'"
        )

        # a new term does not resume a policy that was paused (R5-01), in either direction
        before_id = (await job_ids())[("policy_retention", "sample")]
        for days in (60, 30):
            async with factory() as db:
                assert await series.ensure_policy(db, "retention", "sample", timedelta(days=days))
                await db.commit()
            async with factory() as db:
                got = (
                    await db.execute(
                        text(
                            "SELECT job_id, scheduled, config ->> 'drop_after' "
                            "FROM timescaledb_information.jobs WHERE proc_name = "
                            "'policy_retention' AND hypertable_name = 'sample'"
                        )
                    )
                ).one()
            assert got[1] is False
            assert got[2] == f"{days} days"
            assert got[0] != before_id
            before_id = got[0]
        ids = await job_ids()  # the identities moved

        # 7. R3-01: a policy written in months is not the same as one in days, though PostgreSQL
        #    says ``1 month = 30 days``: it is replaced, then left alone
        await sql("SELECT remove_retention_policy('sample_status', if_exists => true)")
        await sql("SELECT add_retention_policy('sample_status', INTERVAL '1 month')")
        async with factory() as db:
            assert await series.ensure_policy(db, "retention", "sample_status", timedelta(days=30))
            assert not await series.ensure_policy(
                db, "retention", "sample_status", timedelta(days=30)
            )
            await db.commit()
    finally:
        await engine.dispose()


async def test_a_failure_that_is_not_a_bad_interval_is_not_taken_for_an_altered_window() -> None:
    """R6-02: a reading that failed for another reason goes up (the caller tells it), it is not
    counted as the operator's change; a value that is not an interval (class 22) is."""

    class Nested:
        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *_exc: object) -> None:
            return None

    class Orig(Exception):  # noqa: N818
        def __init__(self, sqlstate: str) -> None:
            super().__init__(sqlstate)
            self.sqlstate = sqlstate

    class Broken:
        def __init__(self, sqlstate: str) -> None:
            self.sqlstate = sqlstate

        def begin_nested(self) -> Nested:
            return Nested()

        async def execute(self, *_a: object, **_k: object) -> None:
            raise DBAPIError("SELECT 1", None, Orig(self.sqlstate))

    with pytest.raises(DBAPIError):  # insufficient_privilege
        await metrics._refresh_windows_altered(Broken("42501"), [7])  # type: ignore[arg-type]
    with pytest.raises(DBAPIError):  # query_canceled
        await metrics._refresh_windows_altered(Broken("57014"), [7])  # type: ignore[arg-type]
    assert await metrics._refresh_windows_altered(Broken("22007"), [7]) == 1  # type: ignore[arg-type]


def test_a_pause_is_told_even_when_the_job_has_been_idle_for_days() -> None:
    problem = health.retention_problem({"policy_idle_h": 100.0, "policy_altered": 1.0})
    assert problem is not None
    assert "pausados" in problem
    assert "sin ejecutarse" in (health.retention_problem({"policy_idle_h": 100.0}) or "")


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
