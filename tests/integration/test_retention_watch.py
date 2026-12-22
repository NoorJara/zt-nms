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
from ztnms.modules.selfhealth import health, metrics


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

        async def go() -> None:
            engine = create_engine(clean, pool_size=1)
            factory = create_session_factory(engine)
            try:
                async with factory() as db:
                    await db.execute(
                        text(
                            "INSERT INTO sample (time, item_id, value) VALUES "
                            "(now() - interval '100 days', 1, 1), (now(), 1, 2)"
                        )
                    )
                    await series.apply_policies(db, 30, 365)
                    await db.commit()

                async with factory() as db:  # expired data is there and nothing has purged it yet
                    before = await metrics.gather_retention(db, clean)
                assert before["system.storage.retention_lag_d"][0] > 60
                assert health.retention_problem(_short(before)) is not None

                async with factory() as db:  # the job the scheduler would run, run by hand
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
                    after = await metrics.gather_retention(db, clean)
                assert rows == 1  # the old chunk went, the recent one stayed
                assert after["system.storage.retention_lag_d"][0] == 0
                assert health.retention_problem(_short(after)) is None

                # jobs that never finished a run are counted from when the policies were made
                async with factory() as db:
                    await db.execute(
                        text(
                            "UPDATE app_setting SET value = to_jsonb((now() - interval '5 days')"
                            "::text) WHERE key = :k"
                        ),
                        {"k": series.POLICIES_APPLIED_KEY},
                    )
                    await db.commit()
                    stale = await metrics.gather_retention(db, clean)
                assert stale["system.storage.policy_idle_h"][0] > 100
                problem = health.retention_problem(_short(stale))
                assert problem is not None
                assert "sin ejecutarse" in problem
                assert health.judge("storage", _short(stale))[0] == "degraded"
            finally:
                await engine.dispose()

        asyncio.run(go())
    finally:
        _psql(settings, "postgres", f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)')


def _short(values: metrics.Metrics) -> dict[str, float]:
    return {k.removeprefix("system.storage."): v for k, (v, _u) in values.items()}


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"retention_lag_d": 5.0}, "datos vencidos"),
        ({"policy_idle_h": 60.0}, "sin ejecutarse"),
    ],
)
def test_each_failure_of_the_purge_is_told(change: dict[str, float], said: str) -> None:
    problem = health.retention_problem(change)
    assert problem is not None
    assert said in problem
    assert health.judge("storage", {"disk_free_pct": 50.0, **change})[0] == "degraded"


@pytest.mark.parametrize(
    "values",
    [{}, {"retention_lag_d": 0.0}, {"retention_lag_d": 1.4, "policy_idle_h": 20.0}],
)
def test_a_healthy_purge_or_no_reading_is_not_a_problem(values: dict[str, float]) -> None:
    assert health.retention_problem(values) is None
    assert health.judge("storage", {"disk_free_pct": 50.0, **values})[0] == "ok"
