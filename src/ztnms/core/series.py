"""Time-series storage and queries (TimescaleDB, ARCHITECTURE 6.3, M6). Core: the poller writes,
the web reads. Items are identified by ``catalog_item.id``."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import db_roles

RAW_MAX_RANGE = timedelta(hours=26)  # longer ranges read the hourly aggregate
POINTS = 240  # a chart never needs more


@dataclass(frozen=True, slots=True)
class Point:
    at: datetime
    value: float
    low: float | None = None  # min of the bucket (aggregates only)
    high: float | None = None


@dataclass(frozen=True, slots=True)
class StatusPoint:
    at: datetime
    value: str


async def write_samples(db: AsyncSession, at: datetime, rows: Sequence[tuple[int, float]]) -> int:
    """Insert numeric samples (one timestamp, many items) in a single statement."""
    if not rows:
        return 0
    await db.execute(
        text(
            "INSERT INTO sample (time, item_id, value) "
            "SELECT :t, i, v FROM unnest(CAST(:ids AS int[]), CAST(:vals AS float8[])) AS u(i, v)"
        ),
        {"t": at, "ids": [r[0] for r in rows], "vals": [r[1] for r in rows]},
    )
    return len(rows)


async def write_status(db: AsyncSession, at: datetime, rows: Sequence[tuple[int, str]]) -> int:
    if not rows:
        return 0
    await db.execute(
        text(
            "INSERT INTO sample_status (time, item_id, value_text) "
            "SELECT :t, i, v FROM unnest(CAST(:ids AS int[]), CAST(:vals AS text[])) AS u(i, v)"
        ),
        {"t": at, "ids": [r[0] for r in rows], "vals": [r[1] for r in rows]},
    )
    return len(rows)


async def last_status(db: AsyncSession, item_ids: Sequence[int]) -> dict[int, str]:
    """Latest stored state per item (to write a state only when it changes)."""
    if not item_ids:
        return {}
    rows = await db.execute(
        text(
            "SELECT DISTINCT ON (item_id) item_id, value_text FROM sample_status "
            "WHERE item_id = ANY(CAST(:ids AS int[])) AND time > now() - interval '60 days' "
            "ORDER BY item_id, time DESC"
        ),
        {"ids": list(item_ids)},
    )
    return {int(i): v for i, v in rows.all()}


async def update_last(
    db: AsyncSession,
    at: datetime,
    rows: Sequence[tuple[int, float | None, str | None, str | None]],
    *,
    poll_slots: dict[int, datetime] | None = None,
    read_at: datetime | None = None,
) -> None:
    """Set the last reading of monitored items: (monitored_id, value, text, error).

    A row with no value and no error only marks the item as polled (a counter's first sample has
    no rate yet). ``at`` is when it was polled; ``read_at`` when the values were asked, which is
    what dates them (ADR-091)."""
    if not rows:
        return
    await db.execute(
        text(
            "UPDATE monitored_item m SET "
            " last_polled_at = :t,"
            " poll_slot_at = COALESCE(u.slot, m.poll_slot_at),"
            " last_value = CASE WHEN u.val IS NOT NULL OR u.txt IS NOT NULL"
            "                   THEN u.val ELSE m.last_value END,"
            " last_text = CASE WHEN u.val IS NOT NULL OR u.txt IS NOT NULL"
            "                  THEN u.txt ELSE m.last_text END,"
            " last_at = CASE WHEN u.val IS NOT NULL OR u.txt IS NOT NULL"
            "               THEN :r ELSE m.last_at END,"
            " last_error = u.err "
            "FROM unnest(CAST(:ids AS int[]), CAST(:vals AS float8[]), "
            "            CAST(:txts AS text[]), CAST(:errs AS text[]), "
            "            CAST(:slots AS timestamptz[])) AS u(id, val, txt, err, slot) "
            "WHERE m.id = u.id"
        ),
        {
            "t": at,
            "r": read_at or at,
            "ids": [r[0] for r in rows],
            "vals": [r[1] for r in rows],
            "txts": [r[2] for r in rows],
            "errs": [r[3] for r in rows],
            "slots": [(poll_slots or {}).get(r[0]) for r in rows],
        },
    )


@dataclass(frozen=True, slots=True)
class Range:
    label: str
    delta: timedelta


RANGES = {
    "1h": Range("1 hora", timedelta(hours=1)),
    "6h": Range("6 horas", timedelta(hours=6)),
    "24h": Range("24 horas", timedelta(hours=24)),
    "7d": Range("7 días", timedelta(days=7)),
}


async def read_series(
    db: AsyncSession, item_id: int, rng: timedelta, *, now: datetime | None = None
) -> list[Point]:
    """Numeric points of an item, at most ~POINTS: raw buckets for short ranges, the hourly
    aggregate (with min/max) for long ones."""
    end = now or datetime.now(UTC)
    start = end - rng
    bucket = max(rng / POINTS, timedelta(seconds=1))
    if rng <= RAW_MAX_RANGE:
        rows = await db.execute(
            text(
                "SELECT time_bucket(CAST(:b AS interval), time) AS t, avg(value), min(value), "
                "max(value) FROM sample WHERE item_id = :i AND time >= :s AND time <= :e "
                "GROUP BY 1 ORDER BY 1"
            ),
            {"b": bucket, "i": item_id, "s": start, "e": end},
        )
    else:
        bucket = max(bucket, timedelta(hours=1))
        rows = await db.execute(
            text(
                "SELECT time_bucket(CAST(:b AS interval), bucket) AS t, avg(avg), min(min), "
                "max(max) FROM sample_1h WHERE item_id = :i AND bucket >= :s AND bucket <= :e "
                "GROUP BY 1 ORDER BY 1"
            ),
            {"b": bucket, "i": item_id, "s": start, "e": end},
        )
    return [Point(t, float(a), float(lo), float(hi)) for t, a, lo, hi in rows.all()]


async def read_status(
    db: AsyncSession, item_id: int, rng: timedelta, *, now: datetime | None = None
) -> list[StatusPoint]:
    end = now or datetime.now(UTC)
    rows = await db.execute(
        text(
            "(SELECT time, value_text FROM sample_status WHERE item_id = :i AND time >= :s "
            " AND time <= :e ORDER BY time) UNION ALL "
            "(SELECT time, value_text FROM sample_status WHERE item_id = :i AND time < :s "
            " ORDER BY time DESC LIMIT 1) ORDER BY 1"
        ),
        {"i": item_id, "s": end - rng, "e": end},
    )
    return [StatusPoint(t, v) for t, v in rows.all()]


# --- retention and compression (applied by the poller from ZTNMS_RETENTION_*) -----------------


async def apply_policies(db: AsyncSession, raw_days: int, hourly_days: int) -> None:
    """Idempotent: re-applying with the same values changes nothing; new values replace the old.
    Only the owner of the tables may: with the services' own role ``ztnms migrate`` does it."""
    if not await db_roles.owns(db, "sample"):
        return
    statements: tuple[tuple[str, dict[str, timedelta]], ...] = (
        ("SELECT remove_retention_policy('sample', if_exists => true)", {}),
        (
            "SELECT add_retention_policy('sample', CAST(:d AS interval))",
            {"d": timedelta(days=raw_days)},
        ),
        ("SELECT remove_retention_policy('sample_status', if_exists => true)", {}),
        (
            "SELECT add_retention_policy('sample_status', CAST(:d AS interval))",
            {"d": timedelta(days=raw_days)},
        ),
        ("SELECT remove_compression_policy('sample', if_exists => true)", {}),
        ("SELECT add_compression_policy('sample', INTERVAL '7 days')", {}),
        ("SELECT remove_retention_policy('sample_1h', if_exists => true)", {}),
        (
            "SELECT add_retention_policy('sample_1h', CAST(:d AS interval))",
            {"d": timedelta(days=hourly_days)},
        ),
    )
    for sql, params in statements:
        await db.execute(text(sql), params)
    await mark_policies_applied(db)


POLICIES_APPLIED_KEY = "series.policies_applied_at"


async def mark_policies_applied(db: AsyncSession) -> None:
    """Note when the policies were last (re)created: a policy that has never run since then is
    measured from this moment by the self-health check (a new job has no last run to count from)."""
    await db.execute(
        text(
            "INSERT INTO app_setting (key, value, description) "
            "VALUES (:k, to_jsonb(now()::text), 'Políticas de retención aplicadas') "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"
        ),
        {"k": POLICIES_APPLIED_KEY},
    )
