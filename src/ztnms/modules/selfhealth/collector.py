"""The internal collector (M9, ADR-042): once a minute it reads the system's own metrics, writes
them as ordinary samples of the internal node ``zt-nms-self`` and wakes the alert evaluator.
It is not an SNMP poller: nothing here touches the network."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import selfnode, series
from ztnms.core.bus import notify
from ztnms.core.config import Settings
from ztnms.core.logging import get_logger
from ztnms.modules.selfhealth import metrics, notices, work

log = get_logger("ztnms.selfhealth")
INTERVAL_S = 60


async def collect_once(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    cache: dict[tuple[str, str], tuple[int, int]] | None = None,
    *,
    at: datetime | None = None,
) -> dict[str, float]:
    """One collection: returns what it wrote (metric key -> value)."""
    at = at or datetime.now(UTC)
    cache = cache if cache is not None else {}
    async with factory() as db:
        node = await selfnode.ensure_self_node(db)
        values = await metrics.gather_all(db, settings)
        samples: list[tuple[int, float]] = []
        last: list[tuple[int, float | None, str | None, str | None]] = []
        for key, (value, unit) in values.items():
            item_id, mon_id = await selfnode.ensure_item(db, node.id, key, unit=unit, cache=cache)
            samples.append((item_id, value))
            last.append((mon_id, value, None, None))
        await series.write_samples(db, at, samples)
        await series.update_last(db, at, last)
        watched = {
            k: v
            for k, (v, _u) in values.items()
            # without the alerting module there is no receiver: nothing to open or to close
            if "alerting" in settings.module_names or not k.startswith("system.trapd.")
        }
        await notices.evaluate(db, node.id, watched)
        if "poller" in settings.module_names:
            await work.publish(db, settings, node.id)
        await notify(db, "poller_round", str(node.id))  # wakes the alert evaluator on commit
        await db.commit()
    return {k: v for k, (v, _u) in values.items()}


async def run(factory: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    """Forever: collect every ``INTERVAL_S`` seconds (a failed round is logged, never fatal)."""
    cache: dict[tuple[str, str], tuple[int, int]] = {}
    log.info("selfhealth_ready", interval_s=INTERVAL_S)
    while True:
        try:
            await collect_once(factory, settings, cache)
        except Exception as exc:  # keep the worker alive; retried next minute
            cache.clear()
            log.warning("selfhealth_collect_failed", error=type(exc).__name__)
        await asyncio.sleep(INTERVAL_S)
