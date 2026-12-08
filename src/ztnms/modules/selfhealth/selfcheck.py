"""Self-check of the ``selfhealth`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from ztnms.core.diagnostics import FAIL, OK, UNKNOWN, Check, Context, Report
from ztnms.modules.selfhealth import health


async def check(ctx: Context) -> Report:
    report = await health.report(ctx.db, ctx.settings)
    _values, at = await health.latest_values(ctx.db)
    status = {"ok": OK, "degraded": FAIL}.get(report["status"], UNKNOWN)
    bad = [n for n, s in report["subsystems"].items() if s.get("status") == "degraded"]
    return Report(
        smoke=Check(
            "informe de salud del sistema",
            status,
            "degradado: " + ", ".join(bad) if bad else report["status"],
        ),
        activity="muestra del colector",
        last_ok=at,
    )
