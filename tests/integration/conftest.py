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

TEST_DB = "ztnms_test"
# Environment variables win over .env, so every Settings() in the test session uses the test DB.
os.environ["ZTNMS_DB_NAME"] = TEST_DB


def installed_modules() -> list[str]:
    return sorted(d.name for d in MODULES_DIR.iterdir() if (d / "manifest.py").is_file())


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "/integration/" in str(item.path):
            item.add_marker(pytest.mark.integration)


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
    yield
    config.get_settings.cache_clear()


@pytest.fixture
def settings() -> Settings:
    return Settings()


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
