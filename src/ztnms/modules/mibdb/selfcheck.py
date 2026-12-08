"""Self-check of the ``mibdb`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from ztnms.core.diagnostics import FAIL, OK, UNKNOWN, Check, Context, Report
from ztnms.modules.mibdb.resolver import get_index


async def check(ctx: Context) -> Report:
    index = await get_index(ctx.db)
    try:
        found = index.resolve("1.3.6.1.2.1.1.3.0")
        # any OID resolves to its nearest known ancestor: «iso» alone proves nothing
        named = found.node.name.startswith("sysUpTime")
        smoke = Check(
            "resolver sysUpTime",
            OK if named else UNKNOWN,
            f"{found.node.name if named else 'ninguna MIB cargada lo nombra'}"
            f" · {len(index.by_oid)} objetos",
        )
    except Exception as exc:
        smoke = Check("resolver sysUpTime", FAIL, type(exc).__name__)
    return Report(
        smoke=smoke,
        limits=("Dos MIB de Huawei RTN no compilan (CLAUDE.md, pendientes fuera de hito)",),
    )
