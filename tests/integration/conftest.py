"""Integration fixtures. These tests never skip silently: missing infrastructure is a failure.

They run against a SEPARATE database (``ztnms_test``) on the dev server, created and migrated at the
start of the session, so they never touch the data of the dev stack (``ztnms``) used by people.
"""

import asyncio
import os
from collections.abc import AsyncIterator, Iterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from ztnms.core import config
from ztnms.core.config import Settings
from ztnms.core.db import create_engine
from ztnms.core.migrations import upgrade
from ztnms.core.modules import MODULES_DIR, load_modules

TEST_DB = os.environ.get("ZTNMS_TEST_DB", "ztnms_test")
# Environment variables win over .env, so every Settings() in the test session uses the test DB.
os.environ["ZTNMS_DB_NAME"] = TEST_DB


def installed_modules() -> list[str]:
    return sorted(d.name for d in MODULES_DIR.iterdir() if (d / "manifest.py").is_file())


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "/integration/" in str(item.path):
            item.add_marker(pytest.mark.integration)
        if os.environ.get("ZTNMS_TEST_AS_APP") and any(p in item.nodeid for p in NEEDS_OWNER):
            item.add_marker(pytest.mark.skip(reason="needs the owner of the schema"))


async def _ensure_database(settings: Settings) -> None:
    import asyncpg

    conn = await asyncpg.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        database="postgres",
    )
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", TEST_DB)
        if not exists:
            await conn.execute(f'CREATE DATABASE "{TEST_DB}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session", autouse=True)
def test_database() -> Iterator[None]:
    config.get_settings.cache_clear()
    settings = Settings()
    assert settings.db_name == TEST_DB
    try:
        asyncio.run(_ensure_database(settings))
    except OSError as exc:
        pytest.fail(
            f"cannot reach zt-db at {settings.db_host}:{settings.db_port} ({exc}). Run `make up`."
        )
    # The test database has the tables of EVERY installed module, whatever the dev .env enables.
    upgrade(settings, load_modules(installed_modules()))
    if os.environ.get("ZTNMS_TEST_AS_APP"):  # the whole suite as the role of the services
        _use_app_role(settings)
    yield
    config.get_settings.cache_clear()


OWNER_SETTINGS: Settings | None = None  # the owner's settings when the suite runs as the app role


def _use_app_role(owner: Settings) -> None:
    import secrets

    global OWNER_SETTINGS
    OWNER_SETTINGS = owner.model_copy()

    from ztnms.core import db_roles

    # one role per database: a role is marked as belonging to the database it was made for
    name, password = f"{owner.db_name}_app", secrets.token_urlsafe(24)

    async def create() -> None:
        engine = create_engine(owner, pool_size=1)
        try:
            await db_roles.ensure_app_role(engine, name, password)
        finally:
            await engine.dispose()

    asyncio.run(create())
    os.environ["ZTNMS_DB_USER"] = name
    os.environ["ZTNMS_DB_PASSWORD"] = password
    config.get_settings.cache_clear()


# These set up or check things only the owner of the schema may do (create databases, run
# migrations, TRUNCATE, disable triggers, empty backup_run, retention policies). Under
# ZTNMS_TEST_AS_APP they are skipped; they run in the normal suite.
NEEDS_OWNER = (
    "test_alert_schema.py::",
    "test_audit.py::test_entries_cannot_be_edited_or_deleted",
    "test_backups.py::",
    "test_cli_consent.py::test_truncating_voids_the_authorizations",
    "test_cli_pool.py::test_migration_0011",
    "test_console_three_flows.py::test_an_existing_conflict_is_shown",
    "test_db.py::test_timescale_hypertable",
    "test_migration_00",
    "test_node_fields.py::test_the_node_types_are_seeded",
    "test_pop_rules.py::test_migration_0015",
    "test_retention_watch.py::test_the_purge",
    "test_pop_schema.py::test_pop_schema_is_additive",
    "test_series_schema.py::",
    "test_series_store.py::test_long_ranges_read",
    "test_series_store.py::test_policies_are_idempotent",
)


@pytest.fixture
def settings() -> Settings:
    # Most integration scenarios drive a single immediate tick. Scheduling tests opt into
    # deterministic release phases explicitly and use controlled time.
    return Settings().model_copy(update={"poller_spread_starts": False})


@pytest.fixture
async def engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    eng = create_engine(settings, pool_size=1)
    try:
        async with eng.connect():
            pass
    except (OSError, Exception) as exc:
        await eng.dispose()
        pytest.fail(
            f"cannot reach zt-db at {settings.db_host}:{settings.db_port} "
            f"({type(exc).__name__}). Run `make up` first."
        )
    yield eng
    await eng.dispose()


LAB_NEO4J_URI = "bolt://127.0.0.1:7687"
LAB_NEO4J_USER = "neo4j"
LAB_NEO4J_PASSWORD = "zt-lab-neo4j-pw"


@pytest.fixture(scope="session")
def lab_neo4j() -> str:
    """The fictitious lab graph, (re)loaded once per session by the lab's own idempotent seed
    script. It is the only code that writes to Neo4j, and only to zt-lab-neo4j; zt-nms reads."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "lab/scripts/seed_neo4j.py"
    spec = importlib.util.spec_from_file_location("seed_neo4j", path)
    assert spec is not None
    assert spec.loader is not None
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    seed.check_target(LAB_NEO4J_URI)
    from neo4j import GraphDatabase

    with (
        GraphDatabase.driver(LAB_NEO4J_URI, auth=(LAB_NEO4J_USER, LAB_NEO4J_PASSWORD)) as driver,
        driver.session() as session,
    ):
        session.execute_write(seed.seed)
    return LAB_NEO4J_URI
