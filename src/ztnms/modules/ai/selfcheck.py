"""Self-check of the ``ai`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from ztnms.core.crypto import SecretBox
from ztnms.core.diagnostics import FAIL, OFF, OK, UNKNOWN, Check, Context, Report, not_asked
from ztnms.modules.ai import backend_config


async def check(ctx: Context) -> Report:
    name = "motor del asistente"
    row = await backend_config.load(ctx.db)
    backend = (
        backend_config.build(row, ctx.settings, SecretBox(ctx.settings.secret_key)) if row else None
    )
    if row is None or backend is None:
        dep = Check(name, OFF, "sin modelo configurado en la web: el asistente responde sin modelo")
    elif not ctx.live:
        state = {True: OK, False: FAIL, None: UNKNOWN}[row.last_test_ok]
        dep = Check(name, state, "según la última prueba") if state != UNKNOWN else not_asked(name)
    else:
        up = await backend.available()
        dep = Check(name, OK if up else FAIL, "responde" if up else "no responde")
    tested = row.last_test_at if row else None
    ok = tested if row and row.last_test_ok else None
    return Report(
        smoke=Check("asistente sin modelo", OK, "las respuestas por reglas no dependen del motor"),
        dependencies=[dep],
        activity="prueba del motor",
        last_ok=ok,
        last_failure=tested if row and row.last_test_ok is False else None,
        failure=(row.last_test_error or "") if row else "",
        limits=("Corpus real y API externa sin validar (BLOQUEOS)",),
    )
