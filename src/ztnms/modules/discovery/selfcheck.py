"""Self-check of the ``discovery`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from sqlalchemy import func, select

from ztnms.core.diagnostics import FAIL, OK, Check, Context, Report
from ztnms.core.models import NodeStage
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog


async def check(ctx: Context) -> Report:
    try:
        load_catalog(default_profiles_dir())
        smoke = Check("cargar los perfiles de equipos", OK, "todos los perfiles son válidos")
    except Exception as exc:
        smoke = Check("cargar los perfiles de equipos", FAIL, type(exc).__name__)
    last_ok = await ctx.db.scalar(
        select(func.max(NodeStage.finished_at)).where(NodeStage.status == "ok")
    )
    bad = (
        await ctx.db.execute(
            select(NodeStage.finished_at, NodeStage.stage, NodeStage.reason)
            .where(NodeStage.status == "failed")
            .order_by(NodeStage.finished_at.desc().nulls_last())
            .limit(1)
        )
    ).first()
    return Report(
        smoke=smoke,
        activity="etapa de incorporación",
        last_ok=last_ok,
        last_failure=bad[0] if bad else None,
        failure=f"{bad[1]}: {bad[2] or ''}" if bad else "",
        limits=("Familias sin dato real sin validar (sin dato real del fabricante)",),
    )
