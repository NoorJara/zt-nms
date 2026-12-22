"""The ``evaluator`` worker: re-evaluates the rules each time the poller finishes a node (woken
through the bus) and at least every 30 s, so a stopped poller still lets stale alerts be noticed."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from sqlalchemy import text

from ztnms.core import db_roles, series
from ztnms.core.logging import get_logger
from ztnms.core.modules import WorkerContext
from ztnms.modules.alerting.evaluator import Evaluator
from ztnms.modules.alerting.notify import Notifier
from ztnms.modules.alerting.notify import enabled as ntfy_enabled

log = get_logger("ztnms.alerting")
CHANNEL = "poller_round"
COALESCE_S = 1.5  # a poller round notifies once per node: evaluate once for the burst


async def apply_retention(ctx: WorkerContext) -> None:
    """Drop whole chunks of the event log older than ZTNMS_ALERT_RETENTION_DAYS (idempotent)."""
    if ctx.db is None:
        return
    days = int(ctx.settings.alert_retention_days)
    async with ctx.db() as db:
        if not await db_roles.owns(db, "alert_event"):
            return  # ``ztnms migrate`` applies it, as the owner of the table
        await db.execute(text("SELECT remove_retention_policy('alert_event', if_exists => true)"))
        await db.execute(
            text("SELECT add_retention_policy('alert_event', CAST(:d AS interval))"),
            {"d": timedelta(days=days)},
        )
        await series.mark_policies_applied(db)
        await db.commit()


async def evaluate(ctx: WorkerContext) -> None:
    if ctx.db is None or ctx.bus is None:
        raise RuntimeError("the evaluator needs the database and the bus")
    try:
        await apply_retention(ctx)
    except Exception as exc:  # the log still works without the policy
        log.warning("alert_retention_failed", error=type(exc).__name__)
    ev = Evaluator(ctx.db)
    notifier = Notifier(ctx.db, ctx.settings)
    log.info("ntfy", enabled=ntfy_enabled(ctx.settings))  # whether, never where
    log.info("evaluator_ready", rules=len(ev.defaults))
    async for _wakeup in ctx.bus.wakeups(CHANNEL, interval=30):
        try:
            await asyncio.sleep(COALESCE_S)
            stats = await ev.run_once()
            await notifier.tick()
            if stats.opened or stats.resolved or stats.changed:
                log.info(
                    "alerts_changed",
                    opened=stats.opened,
                    resolved=stats.resolved,
                    changed=stats.changed,
                )
        except Exception as exc:  # keep the worker alive; retried on the next wakeup
            log.warning("alert_pass_failed", error=type(exc).__name__)
