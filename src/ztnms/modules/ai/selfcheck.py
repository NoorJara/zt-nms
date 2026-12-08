"""Self-check of the ``ai`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from ztnms.core.diagnostics import FAIL, OFF, OK, UNKNOWN, Check, Context, Report, not_asked
from ztnms.modules.ai import backend_config
from ztnms.modules.ai.tools import TOOLS


async def check(ctx: Context) -> Report:
    name = "motor del asistente"
    row = await backend_config.load(ctx.db)
    # the same choice the assistant makes: the one saved on the web, else the environment's
    backend = await backend_config.resolve(ctx.db, ctx.settings)
    if backend is None:
        dep = Check(name, OFF, "sin modelo configurado: el asistente responde sin modelo")
    elif not ctx.live:
        tested_ok = row.last_test_ok if row else None
        state = {True: OK, False: FAIL, None: UNKNOWN}[tested_ok]
        dep = Check(name, state, "según la última prueba") if state != UNKNOWN else not_asked(name)
    else:
        up = await backend.available()
        dep = Check(name, OK if up else FAIL, "responde" if up else "no responde")
    tested = row.last_test_at if row else None
    ok = tested if row and row.last_test_ok else None
    return Report(
        smoke=Check(
            "herramientas de consulta del asistente",
            OK if TOOLS else FAIL,
            f"{len(TOOLS)} herramientas de solo lectura registradas",
        ),
        dependencies=[dep],
        activity="prueba del motor",
        last_ok=ok,
        last_failure=tested if row and row.last_test_ok is False else None,
        failure=(row.last_test_error or "") if row else "",
        limits=(
            "No comprueba la calidad de una respuesta",
            "Corpus real y API externa sin validar (BLOQUEOS)",
        ),
    )
