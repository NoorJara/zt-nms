"""Self-check of the ``topology`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from sqlalchemy import func, select

from ztnms.core.diagnostics import OK, UNKNOWN, Check, Context, Report
from ztnms.core.models import TopologyLink


async def check(ctx: Context) -> Report:
    count, last = (
        await ctx.db.execute(select(func.count(), func.max(TopologyLink.last_seen_at)))
    ).one()
    return Report(
        smoke=Check("enlaces guardados", OK if count else UNKNOWN, f"{count} enlaces"),
        activity="enlace visto",
        last_ok=last,
        limits=("LLDP solo por CLI (ADR-033)", "OSPF/MPLS reales pendientes (BLOQUEOS, M13)"),
    )
