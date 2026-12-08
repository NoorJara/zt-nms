"""Self-check of the ``mibdb`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from ztnms.core.diagnostics import FAIL, OK, Check, Context, Report
from ztnms.modules.mibdb.resolver import get_index


async def check(ctx: Context) -> Report:
    index = await get_index(ctx.db)
    try:
        found = index.resolve("1.3.6.1.2.1.1.3.0")
        smoke = Check("resolver sysUpTime", OK, f"{found.node.name} · {len(index.by_oid)} objetos")
    except Exception as exc:
        smoke = Check("resolver sysUpTime", FAIL, type(exc).__name__)
    return Report(
        smoke=smoke,
        limits=("Dos MIB de Huawei RTN no compilan (CLAUDE.md, pendientes fuera de hito)",),
    )
