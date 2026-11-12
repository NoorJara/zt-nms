"""Scheduled backups (M3, ADR-027 D2): the zt-backup script runs requested and scheduled backups,
keeps N, reports an unwritable directory, and its dumps restore into a clean database.

The script runs in a throw-away container of the database image (zt-test-backup-*) against the
test database, in ZTNMS_BACKUP_ONCE mode; the dev stack's own zt-backup is not involved.
"""

import secrets
import subprocess
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AppSetting, BackupRun
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging" / "zt-backup.sh"
DB_IMAGE = "timescale/timescaledb-ha:pg16.15-ts2.31.0"


def run_backup_once(settings: Settings, out: Path, *, keep: int, at: str, ro: bool = False) -> str:
    name = f"zt-test-backup-{secrets.token_hex(3)}"
    cmd = [
        "docker", "run", "--rm", "--name", name, "--network", "zt-nms",
        "--entrypoint", "/bin/bash",
        "-e", f"ZTNMS_DB_NAME={settings.db_name}",
        "-e", f"ZTNMS_DB_USER={settings.db_user}",
        "-e", f"ZTNMS_DB_PASSWORD={settings.db_password.get_secret_value()}",
        "-e", f"ZTNMS_BACKUP_KEEP={keep}",
        "-e", f"ZTNMS_BACKUP_TIME={at}",
        "-e", "ZTNMS_BACKUP_ONCE=1",
        "-v", f"{SCRIPT}:/opt/zt-nms/zt-backup.sh:ro",
        "-v", f"{out}:/backups{':ro' if ro else ''}",
        DB_IMAGE, "/opt/zt-nms/zt-backup.sh",
    ]  # fmt: skip
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


async def _reset(engine: AsyncEngine) -> None:
    async with create_session_factory(engine)() as db:
        await db.execute(delete(BackupRun))
        await db.commit()


async def _request(engine: AsyncEngine, n: int) -> None:
    async with create_session_factory(engine)() as db:
        for _ in range(n):
            db.add(BackupRun(kind="manual", status="requested"))
            await db.commit()


async def _runs(engine: AsyncEngine) -> list[BackupRun]:
    async with create_session_factory(engine)() as db:
        return list((await db.execute(select(BackupRun).order_by(BackupRun.id))).scalars())


@pytest.fixture
def out_dir(tmp_path: Path) -> Path:
    d = tmp_path / "backups"
    d.mkdir()
    d.chmod(0o777)  # the container user (uid 1000) must write here whatever uid runs pytest
    return d


async def test_requested_backups_and_retention(
    settings: Settings, engine: AsyncEngine, out_dir: Path
) -> None:
    await _reset(engine)
    (out_dir / "ztnms-0.2.0-20261101-000000.dump").write_bytes(b"pre-update dump")  # untouched
    await _request(engine, 3)
    log = run_backup_once(settings, out_dir, keep=2, at="23:59")
    assert "backup_ok" in log
    runs = await _runs(engine)
    assert [r.status for r in runs] == ["pruned", "ok", "ok"]
    files = sorted(p.name for p in out_dir.iterdir())
    assert files == sorted([*(r.filename for r in runs[1:]), "ztnms-0.2.0-20261101-000000.dump"])
    for r in runs[1:]:
        assert r.size_bytes
        assert r.size_bytes > 1000
        assert (out_dir / r.filename).stat().st_mode & 0o077 == 0  # not readable by others
    async with create_session_factory(engine)() as db:
        hb = await db.get(AppSetting, "backup.heartbeat")
    assert hb is not None
    assert hb.value["writable"] is True
    assert hb.value["keep"] == 2


async def test_scheduled_backup_runs_once_per_day(
    settings: Settings, engine: AsyncEngine, out_dir: Path
) -> None:
    await _reset(engine)
    run_backup_once(settings, out_dir, keep=5, at="00:00")
    run_backup_once(settings, out_dir, keep=5, at="00:00")
    runs = await _runs(engine)
    assert len(runs) == 1
    assert runs[0].kind == "scheduled"
    assert runs[0].status == "ok"
    assert runs[0].scheduled_for is not None
    assert abs((runs[0].scheduled_for - date.today()).days) <= 1  # container TZ is UTC


async def test_unwritable_directory_is_reported(
    settings: Settings, engine: AsyncEngine, out_dir: Path
) -> None:
    await _reset(engine)
    await _request(engine, 1)
    run_backup_once(settings, out_dir, keep=2, at="23:59", ro=True)
    runs = await _runs(engine)
    assert runs[0].status == "error"
    assert "no es escribible" in (runs[0].error or "")


async def test_backup_restores_into_a_clean_database(
    settings: Settings, engine: AsyncEngine, out_dir: Path
) -> None:
    await _reset(engine)
    await _request(engine, 1)
    run_backup_once(settings, out_dir, keep=2, at="23:59")
    dump = next(out_dir.glob("zt-backup-*.dump"))
    scratch = "zt_restore_check"
    user = settings.db_user

    def psql(db: str, sql: str) -> str:
        r = subprocess.run(
            ["docker", "exec", "zt-db", "psql", "-X", "-q", "-t", "-A", "-v", "ON_ERROR_STOP=1",
             "-U", user, "-d", db, "-c", sql],
            capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    psql("postgres", f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)')
    psql("postgres", f'CREATE DATABASE "{scratch}"')
    try:
        psql(scratch, "CREATE EXTENSION IF NOT EXISTS timescaledb")
        psql(scratch, "SELECT timescaledb_pre_restore()")
        with dump.open("rb") as fh:
            subprocess.run(
                ["docker", "exec", "-i", "zt-db", "pg_restore", "-U", user, "-d", scratch,
                 "--no-owner"],
                stdin=fh, capture_output=True, timeout=120, check=False,
            )  # fmt: skip
        psql(scratch, "SELECT timescaledb_post_restore()")
        async with engine.connect() as conn:
            users = (await conn.execute(text("SELECT count(*) FROM app_user"))).scalar_one()
            version = (
                await conn.execute(
                    text("SELECT version_num FROM alembic_version WHERE version_num ~ '^[0-9]+$'")
                )
            ).scalar_one()
        assert int(psql(scratch, "SELECT count(*) FROM app_user")) == users
        assert (
            psql(scratch, "SELECT version_num FROM alembic_version WHERE version_num ~ '^[0-9]+$'")
            == version
        )
        # the audit trigger survives a restore
        assert (
            psql(scratch, "SELECT count(*) FROM pg_trigger WHERE tgname = 'audit_log_append_only'")
            == "1"
        )
    finally:
        psql("postgres", f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)')


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about"])) as c:
        yield c
    cleanup(settings)


def test_backups_page_and_backup_now(web: TestClient, settings: Settings) -> None:
    run(_reset_new(settings))
    op_token = login(web, make_user(settings, UserRole.OPERATOR))
    assert web.get("/admin/backups").status_code == 403
    web.post("/logout", data={"csrf_token": op_token})
    token = login(web, make_user(settings, UserRole.ADMIN))
    page = web.get("/admin/backups")
    assert page.status_code == 200
    assert "Respaldar ahora" in page.text
    r = web.post("/admin/backups/run", data={"csrf_token": token})
    assert r.status_code == 303
    again = web.post("/admin/backups/run", data={"csrf_token": token})
    assert again.status_code == 409
    assert "pendiente o en curso" in again.text
    runs = run(_runs_new(settings))
    assert [(r.kind, r.status) for r in runs] == [("manual", "requested")]


async def _reset_new(settings: Settings) -> None:
    eng = create_engine(settings, pool_size=1)
    try:
        await _reset(eng)
    finally:
        await eng.dispose()


async def _runs_new(settings: Settings) -> list[BackupRun]:
    eng = create_engine(settings, pool_size=1)
    try:
        return await _runs(eng)
    finally:
        await eng.dispose()
