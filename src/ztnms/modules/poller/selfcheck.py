"""Self-check of the ``poller`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from ztnms.core.diagnostics import FAIL, OFF, OK, Check, Context, Report
from ztnms.core.models import AppSetting, MonitoredItem


async def check(ctx: Context) -> Report:
    items = await ctx.db.scalar(
        select(func.count()).select_from(MonitoredItem).where(MonitoredItem.enabled.is_(True))
    )
    signal = await ctx.db.scalar(
        select(func.max(AppSetting.updated_at)).where(AppSetting.key.startswith("poller.load."))
    )
    alive = signal is not None and signal >= datetime.now(UTC) - timedelta(minutes=3)
    last_ok = await ctx.db.scalar(select(func.max(MonitoredItem.last_at)))
    failing = await ctx.db.scalar(
        select(func.count())
        .select_from(MonitoredItem)
        .where(MonitoredItem.enabled.is_(True), MonitoredItem.last_error.is_not(None))
    )
    bad = await ctx.db.scalar(
        select(func.max(MonitoredItem.last_polled_at)).where(MonitoredItem.last_error.is_not(None))
    )
    smoke = Check(
        "señal reciente del recolector",
        OK if alive else FAIL if items else OFF,
        f"{items} ítems activos, {failing} con error"
        + ("" if alive else "; sin señal en los últimos 3 minutos"),
    )
    return Report(
        smoke=smoke,
        activity="lectura",
        last_ok=last_ok,
        last_failure=bad,
        failure=f"{failing} ítems con error de lectura" if failing else "",
        limits=("Benchmark de 1 h con 50 nodos pendiente (docs/bench/poller-m6.md)",),
    )
