"""Integration fixtures. These tests never skip silently: missing infrastructure is a failure."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from ztnms.core.config import Settings
from ztnms.core.db import create_engine


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "/integration/" in str(item.path):
            item.add_marker(pytest.mark.integration)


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
            f"({type(exc).__name__}). Run `make up && make migrate` first."
        )
    yield eng
    await eng.dispose()
