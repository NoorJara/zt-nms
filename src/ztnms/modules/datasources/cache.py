"""PostgreSQL cache of a source's answers: TTL for live queries, snapshot written by the worker
(M12, ADR-045). When the source does not answer, the last stored answer is served with its age."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import DataSource, DataSourceCache
from ztnms.modules.datasources.client import SourceError

RETRY_AFTER_FAILURE_S = 30  # a source that just failed is not asked again for this long
KEEP_DAYS = 7
CHANGED = "La dirección de la fuente cambió mientras se consultaba: vuelva a consultar."


@dataclass(frozen=True, slots=True)
class Answer:
    """What a view receives. ``state``: live (just asked), cache (fresh), stale (the source did not
    answer: ``age_s`` says how old the data is) or unavailable (no answer and nothing stored)."""

    state: str
    data: Any | None
    age_s: int | None = None
    error: str | None = None
    origin: str | None = None  # live | snapshot (who wrote the stored entry)

    @property
    def usable(self) -> bool:
        return self.data is not None


def _age(moment: datetime | None) -> int | None:
    return None if moment is None else max(0, int((datetime.now(UTC) - moment).total_seconds()))


async def store(
    db: AsyncSession, source_id: int, key: str, payload: Any, *, origin: str = "live"
) -> None:
    stmt = insert(DataSourceCache).values(
        source_id=source_id, key=key, payload=payload, fetched_at=datetime.now(UTC), origin=origin
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["source_id", "key"],
            set_={
                "payload": stmt.excluded.payload,
                "fetched_at": stmt.excluded.fetched_at,
                "origin": stmt.excluded.origin,
            },
        )
    )


async def mark(db: AsyncSession, source: DataSource, error: str | None) -> None:
    """Record that the source answered (or did not) so that pages do not keep waiting for it."""
    source.last_checked_at = datetime.now(UTC)
    source.last_status = "ok" if error is None else "unreachable"
    source.last_error = None if error is None else error[:300]
    await db.flush()


async def unchanged(db: AsyncSession, source_id: int, used_generation: int) -> bool:
    """True while the source is still at the generation an answer was asked under (every change of
    address, user or password raises it, so A -> B -> A does not bring an old answer back). The
    row is locked EXCLUSIVELY until the transaction ends: two operations queue instead of both
    holding a shared lock and then deadlocking on the update, and an edit waits for the answer to
    be stored and then clears it. Call it only after the remote answer is in, never before."""
    current = await db.scalar(
        select(DataSource.generation)
        .where(DataSource.id == source_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return current == used_generation


async def get(
    db: AsyncSession,
    source: DataSource,
    key: str,
    fetch: Callable[[], Awaitable[Any]],
    *,
    force: bool = False,
) -> Answer:
    """The answer for ``key``: from the cache while fresh (TTL of the source), else from the source,
    else (source down) the last stored one, marked stale."""
    used_generation = source.generation  # what this answer is asked under
    row = await db.get(DataSourceCache, (source.id, key))
    age = _age(row.fetched_at) if row else None
    if row is not None and not force and age is not None and age < source.cache_ttl_s:
        return Answer("cache", row.payload, age, origin=row.origin)
    since_check = _age(source.last_checked_at)
    recently_failed = (
        source.last_status == "unreachable"
        and since_check is not None
        and since_check < RETRY_AFTER_FAILURE_S
    )
    error: str | None = None
    if recently_failed:
        error = source.last_error or "sin respuesta"
    else:
        try:
            data = await fetch()
        except SourceError as exc:
            error = str(exc)
            if await unchanged(db, source.id, used_generation):
                await mark(db, source, error)
            await db.commit()
        else:
            if not await unchanged(db, source.id, used_generation):
                await db.commit()  # drop the lock: the address changed while it was asked
                return Answer("unavailable", None, None, CHANGED)
            await store(db, source.id, key, data)
            if source.last_status != "ok":
                await mark(db, source, None)
            await db.commit()
            return Answer("live", data, 0, origin="live")
    if row is not None:
        return Answer("stale", row.payload, age, error, row.origin)
    return Answer("unavailable", None, None, error)


async def prune(db: AsyncSession, source_id: int) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=KEEP_DAYS)
    res = await db.execute(
        delete(DataSourceCache).where(
            DataSourceCache.source_id == source_id, DataSourceCache.fetched_at < cutoff
        )
    )
    return int(getattr(res, "rowcount", 0) or 0)


async def count(db: AsyncSession, source_id: int) -> int:
    rows = await db.execute(
        select(DataSourceCache.key).where(DataSourceCache.source_id == source_id)
    )
    return len(list(rows))
