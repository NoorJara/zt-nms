"""Time-series storage and queries (TimescaleDB, ARCHITECTURE 6.3, M6). Core: the poller writes,
the web reads. Items are identified by ``catalog_item.id``."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import db_roles
from ztnms.i18n import translate_text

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


_POLICY_KEYS = {"retention": ("policy_retention", "drop_after"),
                "compression": ("policy_compression", "compress_after")}  # fmt: skip


async def ensure_policy(db: AsyncSession, kind: str, table: str, after: timedelta) -> bool:
    """Make sure ``table`` has a retention or compression policy of exactly ``after``. A policy
    that already is so is left alone (compared as written, not with interval ``=``, which takes a
    month for 30 days; its job keeps its identity and history); a different or missing one is
    replaced, staying paused if it was. Returns whether anything changed. Owner only."""
    proc, key = _POLICY_KEYS[kind]
    found = (
        await db.execute(
            text(
                "SELECT scheduled, CAST(CAST(config ->> :key AS interval) AS text) = "
                "CAST(CAST(:d AS interval) AS text) FROM timescaledb_information.jobs "
                "WHERE proc_name = :proc AND hypertable_schema = current_schema() "
                "AND hypertable_name = :t"
            ),
            {"proc": proc, "t": table, "key": key, "d": after},
        )
    ).all()
    if any(same for _scheduled, same in found):
        return False
    # a policy somebody paused on purpose stays paused: a new term is not a reason to resume it
    paused = any(not scheduled for scheduled, _same in found)
    await db.execute(
        text(f"SELECT remove_{kind}_policy(CAST(:t AS regclass), if_exists => true)"), {"t": table}
    )
    await db.execute(
        text(f"SELECT add_{kind}_policy(CAST(:t AS regclass), CAST(:d AS interval))"),
        {"t": table, "d": after},
    )
    if paused:
        await db.execute(
            text(
                "SELECT alter_job(job_id, scheduled => false) FROM timescaledb_information.jobs "
                "WHERE proc_name = :proc AND hypertable_schema = current_schema() "
                "AND hypertable_name = :t"
            ),
            {"proc": proc, "t": table},
        )
    return True


async def ensure_refresh_policy(db: AsyncSession) -> bool:
    """The refresh of the hourly aggregate, made by migration 0012: recreated here if it is gone,
    so ``ztnms migrate`` can repair it (a migration that already ran does not run again)."""
    exists = (
        await db.execute(
            text(
                "SELECT (SELECT count(*) FROM timescaledb_information.continuous_aggregates "
                " WHERE view_schema = current_schema() AND view_name = 'sample_1h'), "
                "(SELECT count(*) FROM timescaledb_information.jobs "
                " WHERE proc_name = 'policy_refresh_continuous_aggregate' "
                " AND hypertable_schema = current_schema() AND hypertable_name = 'sample_1h')"
            )
        )
    ).one()
    if not exists[0] or exists[1]:
        return False
    await db.execute(
        text(
            "SELECT add_continuous_aggregate_policy('sample_1h', "
            "start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 hour', "
            "schedule_interval => INTERVAL '30 minutes')"
        )
    )
    return True


async def apply_policies(db: AsyncSession, raw_days: int, hourly_days: int) -> None:
    """Idempotent: re-applying with the same values changes nothing (the jobs are kept); new
    values replace the old. Only the owner of the tables may: with the services' own role
    ``ztnms migrate`` does it."""
    if not await db_roles.owns(db, "sample"):
        return
    raw, hourly = timedelta(days=raw_days), timedelta(days=hourly_days)
    await ensure_policy(db, "retention", "sample", raw)
    await ensure_policy(db, "retention", "sample_status", raw)
    await ensure_policy(db, "compression", "sample", timedelta(days=7))
    await ensure_policy(db, "retention", "sample_1h", hourly)
    await ensure_refresh_policy(db)


def _catalog_only() -> None:
    """The labels of ``RANGES`` are shown through the template, which translates them."""
    translate_text("1 hora")
    translate_text("6 horas")
    translate_text("24 horas")
    translate_text("7 días")
