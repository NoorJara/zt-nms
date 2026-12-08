"""Self-check of the ``validators`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from ztnms.core.diagnostics import FAIL, OK, Check, Context, Report
from ztnms.modules.validators.limits import load_limits


async def check(ctx: Context) -> Report:
    try:
        load_limits()
        smoke = Check("cargar los límites de validación", OK, "límites válidos")
    except Exception as exc:
        smoke = Check("cargar los límites de validación", FAIL, type(exc).__name__)
    return Report(
        smoke=smoke,
        limits=("No guarda historial: no hay «última operación»", "Validador mínimo (ADR-033)"),
    )
