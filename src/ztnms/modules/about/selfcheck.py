"""Self-check of the ``about`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from sqlalchemy import func, select

from ztnms import __version__
from ztnms.core.diagnostics import OK, Check, Context, Report
from ztnms.modules.about.models import AboutVersionSeen


async def check(ctx: Context) -> Report:
    notes = await ctx.db.scalar(select(func.count()).select_from(AboutVersionSeen))
    return Report(Check("versión y tabla propia", OK, f"zt-nms {__version__}; {notes} registros"))
