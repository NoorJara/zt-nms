"""Self-check of the ``datasources`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from urllib.parse import urlparse

from ztnms.core.diagnostics import FAIL, OFF, OK, UNKNOWN, Check, Context, Report, tcp
from ztnms.modules.datasources import service

BOLT_PORT = 7687


async def check(ctx: Context) -> Report:
    sources = await service.list_sources(ctx.db, only_active=True)
    deps: list[Check] = []
    for source in sources:
        label = f"fuente «{source.name}» ({source.type})"
        if ctx.live:
            # only the port: the stored secret is never sent from here (an address may have been
            # changed without retyping it, and this button is an operator's)
            where = urlparse(source.uri)
            if where.hostname is None:
                deps.append(Check(label, UNKNOWN, "dirección no reconocida"))
                continue
            port = where.port or BOLT_PORT
            deps.append(await tcp(label, where.hostname, port))
        else:
            state = {"ok": OK, "unreachable": FAIL}.get(source.last_status or "", UNKNOWN)
            deps.append(Check(label, state, "según la última prueba o sincronización"))
    synced = [s.last_sync_at for s in sources if s.last_sync_at]
    failed = [s for s in sources if s.last_error and s.last_checked_at]
    worst = max(failed, key=lambda s: s.last_checked_at, default=None)  # type: ignore[arg-type,return-value]
    return Report(
        smoke=Check(
            "fuentes activas", OK if sources else OFF, f"{len(sources)} fuente(s) configurada(s)"
        ),
        dependencies=deps,
        activity="sincronización",
        last_ok=max(synced, default=None),
        last_failure=worst.last_checked_at if worst else None,
        failure=(worst.last_error or "") if worst else "",
        limits=(
            "«Probar ahora» comprueba el puerto, no el inicio de sesión (ver Fuentes de datos)",
            "Solo probado con un grafo ficticio (BLOQUEOS, M12)",
        ),
    )
