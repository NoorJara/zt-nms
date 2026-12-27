"""Edits of a data source that overlap another edit, a delete or a test still running. Each one runs
two database sessions against the dev database (rows are named with the web-test prefix)."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from sqlalchemy import delete, func, select

from tests.integration.webtools import PREFIX, cleanup
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import DataSource, DataSourceCache
from ztnms.modules.datasources import cache, service, sync
from ztnms.modules.datasources.registry import TestOutcome

OLD = "bolt://127.0.0.1:1"
NEW = "bolt://127.0.0.1:2"
NAME = f"{PREFIX}carrera"


@pytest.fixture
def clean(settings: Settings) -> Iterator[None]:
    cleanup(settings)
    yield
    cleanup(settings)


@pytest.fixture
async def factory(settings: Settings, clean: None) -> AsyncIterator[Any]:
    engine = create_engine(settings, pool_size=4)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


def _data(uri: str, *, name: str = NAME, secret: str | None = None) -> service.SourceInput:
    return service.SourceInput(
        type="neo4j", name=name, uri=uri, username="neo4j", secret=secret, schema_text="",
        cache_ttl_s=300, sync_interval_s=3600, active=True,
    )  # fmt: skip


async def _make(factory: Any, uri: str = OLD, **cols: Any) -> int:
    async with factory() as db:
        row = DataSource(type="neo4j", name=NAME, uri=uri, username="neo4j", **cols)
        db.add(row)
        await db.commit()
        return int(row.id)


async def test_the_audit_state_is_the_one_found_when_the_row_is_locked(
    settings: Settings, factory: Any
) -> None:
    box = SecretBox(settings.secret_key)
    sid = await _make(factory)
    async with factory() as first, factory() as second:
        stale = await first.get(DataSource, sid)  # the form was opened on OLD
        fresh = await second.get(DataSource, sid)
        assert stale is not None
        assert fresh is not None
        await service.save(second, box, _data(NEW, secret="clave"), source=fresh)
        await second.commit()  # somebody else changed the address meanwhile
        before: dict[str, Any] = {}
        await service.save(first, box, _data(NEW, name=f"{NAME}2"), source=stale, before=before)
        await first.commit()
    assert before["uri"] == NEW  # what this save really replaced, not what the form showed
    assert before["name"] == NAME


async def test_a_source_deleted_between_loading_and_saving_is_a_controlled_error(
    settings: Settings, factory: Any
) -> None:
    box = SecretBox(settings.secret_key)
    sid = await _make(factory)
    async with factory() as first, factory() as second:
        stale = await first.get(DataSource, sid)
        gone = await second.get(DataSource, sid)
        assert stale is not None
        assert gone is not None
        await second.delete(gone)
        await second.commit()
        with pytest.raises(service.SourceGoneError):
            await service.save(first, box, _data(OLD), source=stale)
        await first.rollback()


async def test_two_sources_with_the_same_name_at_once_give_a_form_error(
    settings: Settings, factory: Any
) -> None:
    box = SecretBox(settings.secret_key)
    async with factory() as first, factory() as second:
        await service.save(first, box, _data(OLD))  # flushed, not committed: invisible to second

        async def other() -> None:
            with pytest.raises(service.SourceFormError, match="ese nombre"):
                await service.save(second, box, _data(NEW))  # waits for the unique index
            await second.rollback()

        task = asyncio.create_task(other())
        await asyncio.sleep(0.5)
        await first.commit()
        await task
    async with factory() as db:
        count = await db.scalar(
            select(func.count()).select_from(DataSource).where(DataSource.name == NAME)
        )
    assert count == 1


async def test_changing_the_address_clears_what_the_old_one_answered(
    settings: Settings, factory: Any
) -> None:
    box = SecretBox(settings.secret_key)
    sid = await _make(factory, last_status="ok")
    async with factory() as db:
        db.add(DataSourceCache(source_id=sid, key="k", payload={"servidor": "viejo"}))
        await db.commit()
    async with factory() as db:
        src = await db.get(DataSource, sid)
        assert src is not None
        await service.save(db, box, _data(NEW, secret="clave"), source=src)
        await db.commit()
    async with factory() as db:
        src = await db.get(DataSource, sid)
        assert src is not None
        assert src.last_status == "never"
        assert await cache.count(db, sid) == 0
        # the same address again changes nothing it must not clear
        db.add(DataSourceCache(source_id=sid, key="k", payload={"servidor": "nuevo"}))
        src.last_status = "ok"
        await db.commit()
        await service.save(db, box, _data(NEW, name=f"{NAME}2"), source=src)
        await db.commit()
        assert await cache.count(db, sid) == 1
        assert src.last_status == "ok"


async def test_an_answer_of_the_old_address_is_never_stored_for_the_new_one(
    settings: Settings, factory: Any
) -> None:
    box = SecretBox(settings.secret_key)
    sid = await _make(factory)

    async def fetch() -> dict[str, str]:  # the address is edited while the old one is asked
        async with factory() as other:
            row = await other.get(DataSource, sid)
            assert row is not None
            await service.save(other, box, _data(NEW, secret="clave"), source=row)
            await other.commit()
        return {"servidor": "viejo"}

    async with factory() as db:
        src = await db.get(DataSource, sid)
        assert src is not None
        answer = await cache.get(db, src, "k", fetch)
    assert answer.state == "unavailable"
    assert answer.error == cache.CHANGED
    async with factory() as db:
        assert await cache.count(db, sid) == 0
        src = await db.get(DataSource, sid)
        assert src is not None
        assert src.last_status == "never"  # not «conectada» because the old server answered


async def test_a_test_started_before_the_change_cannot_mark_the_new_address_connected(
    settings: Settings, factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    box = SecretBox(settings.secret_key)
    sid = await _make(factory)

    async def slow_test(_box: SecretBox, _source: DataSource) -> TestOutcome:
        async with factory() as other:  # the edit lands while the test is running
            row = await other.get(DataSource, sid)
            assert row is not None
            await service.save(other, box, _data(NEW, secret="clave"), source=row)
            await other.commit()
        return TestOutcome(True, version="viejo", counts={})

    monkeypatch.setattr(service, "test_source", slow_test)
    async with factory() as db:
        src = await db.get(DataSource, sid)
        assert src is not None
        summary = await sync.sync_source(db, box, src)
        await db.commit()
    assert summary["ok"] is False
    assert summary["error"] == cache.CHANGED
    async with factory() as db:
        src = await db.get(DataSource, sid)
        assert src is not None
        assert src.uri == NEW
        assert src.last_status == "never"
        assert src.last_sync_summary == {}


async def test_a_to_b_to_a_does_not_bring_an_old_answer_back(
    settings: Settings, factory: Any
) -> None:
    box = SecretBox(settings.secret_key)
    sid = await _make(factory)

    async def fetch() -> dict[str, str]:  # the address goes to NEW and back to OLD meanwhile
        for uri in (NEW, OLD):
            async with factory() as other:
                row = await other.get(DataSource, sid)
                assert row is not None
                await service.save(other, box, _data(uri, secret="clave"), source=row)
                await other.commit()
        return {"servidor": "de antes de los dos cambios"}

    async with factory() as db:
        src = await db.get(DataSource, sid)
        assert src is not None
        answer = await cache.get(db, src, "k", fetch)
    assert answer.state == "unavailable"
    assert answer.error == cache.CHANGED
    async with factory() as db:
        src = await db.get(DataSource, sid)
        assert src is not None
        assert src.uri == OLD  # the address is the same as at the start...
        assert src.generation == 2  # ...but it is not the same generation
        assert await cache.count(db, sid) == 0


async def test_two_operations_on_one_source_at_once_do_not_deadlock(
    settings: Settings, factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    box = SecretBox(settings.secret_key)
    sid = await _make(factory)

    async def ok_test(_box: SecretBox, _source: DataSource) -> TestOutcome:
        await asyncio.sleep(0.05)
        return TestOutcome(True, version="1", counts={})

    monkeypatch.setattr(service, "test_source", ok_test)

    async def one() -> dict[str, Any]:
        async with factory() as db:
            src = await db.get(DataSource, sid)
            assert src is not None
            summary = await sync.sync_source(db, box, src)
            await db.commit()
            return summary

    async def read() -> Any:  # a page reading a key and updating the state at the same time
        async with factory() as db:
            src = await db.get(DataSource, sid)
            assert src is not None

            async def fetch() -> dict[str, str]:
                await asyncio.sleep(0.05)
                return {"a": "b"}

            return await cache.get(db, src, "k", fetch, force=True)

    results = await asyncio.wait_for(
        asyncio.gather(one(), one(), read(), read(), return_exceptions=True), timeout=60
    )
    assert not [r for r in results if isinstance(r, BaseException)], results


async def test_a_sync_does_not_hold_the_row_while_it_waits_for_the_remote_snapshot(
    settings: Settings, factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    box = SecretBox(settings.secret_key)
    sid = await _make(factory)
    edited = asyncio.Event()

    async def ok_test(_box: SecretBox, _source: DataSource) -> TestOutcome:
        return TestOutcome(True, version="1", counts={})

    async def slow_snapshot(*_a: Any, **_k: Any) -> dict[str, Any]:
        # the remote queries are running: an edit must go through now, not wait for the sync
        async with factory() as other:
            row = await other.get(DataSource, sid)
            assert row is not None
            await asyncio.wait_for(
                service.save(other, box, _data(NEW, secret="clave"), source=row), timeout=10
            )
            await other.commit()
        edited.set()
        return {"stored": 1}

    from ztnms.modules.datasources import transport

    monkeypatch.setattr(service, "test_source", ok_test)
    monkeypatch.setattr(transport, "snapshot", slow_snapshot)
    async with factory() as db:
        src = await db.get(DataSource, sid)
        assert src is not None
        summary = await sync.sync_source(db, box, src)
        await db.commit()
    assert edited.is_set()
    assert summary == {"ok": False, "error": cache.CHANGED}
    async with factory() as db:
        src = await db.get(DataSource, sid)
        assert src is not None
        assert src.uri == NEW
        assert src.last_status == "never"
        assert src.last_sync_summary == {}


async def test_new_credentials_do_not_keep_serving_what_the_old_ones_could_read(
    settings: Settings, factory: Any
) -> None:
    """A7-02: reducing the account's privileges at the source must empty what was fetched with the
    old one, even if the address is the same."""
    box = SecretBox(settings.secret_key)
    sid = await _make(factory)
    async with factory() as db:
        await cache.store(
            db, sid, "servicio-restringido", {"datos": "visibles con la cuenta vieja"}
        )
        await db.commit()
    async with factory() as db:
        row = await db.get(DataSource, sid)
        assert row is not None
        await service.save(db, box, _data(OLD, secret="cuenta-nueva-restringida"), source=row)
        await db.commit()
    async with factory() as db:
        src = await db.get(DataSource, sid)
        assert src is not None
        assert src.generation == 1
        assert await cache.count(db, sid) == 0, (
            "answers fetched with the old account are still served"
        )
        assert src.last_status == "never"


async def test_a_sync_does_not_overwrite_coordinates_an_operator_just_saved(
    settings: Settings, factory: Any
) -> None:
    """A7-01: the sync decides from a read of the site; a manual save in between must win."""
    from sqlalchemy import update

    from ztnms.core.models import Site
    from ztnms.modules.datasources import transport

    sid = await _make(factory)
    async with factory() as db:
        site = Site(name=f"{PREFIX}a701", nemonico="ZZ701")
        db.add(site)
        await db.commit()
        site_id = site.id
    committed_by_operator = False
    try:
        async with factory() as sync_db:
            source = await sync_db.get(DataSource, sid)
            assert source is not None
            results = [("pop:ZZ701", {"found": True, "site": {"lat": -33.0, "lon": -70.0}})]
            await transport._inherit_coordinates(sync_db, source, results)  # type: ignore[attr-defined]

            async def operator_saves() -> None:
                async with factory() as other:
                    await other.execute(
                        update(Site)
                        .where(Site.id == site_id)
                        .values(lat=-40.0, lon=-72.0, attrs={})
                    )
                    await other.commit()

            try:
                await asyncio.wait_for(operator_saves(), 1.5)
                committed_by_operator = True
            except TimeoutError:
                pass  # the operator's save waits for the sync's transaction: correct behaviour
            await sync_db.commit()
        async with factory() as db:
            found = await db.get(Site, site_id)
            assert found is not None
            if committed_by_operator:
                assert (found.lat, found.lon) == (-40.0, -72.0), "the sync overwrote the operator"
    finally:
        async with factory() as db:
            await db.execute(delete(Site).where(Site.id == site_id))
            await db.commit()
