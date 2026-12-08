"""Self-check of the ``datasources`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from ztnms.core.crypto import SecretBox
from ztnms.core.diagnostics import FAIL, OFF, OK, UNKNOWN, Check, Context, Report
from ztnms.modules.datasources import service


async def check(ctx: Context) -> Report:
    sources = await service.list_sources(ctx.db, only_active=True)
    deps: list[Check] = []
    for source in sources:
        label = f"fuente «{source.name}» ({source.type})"
        if ctx.live:
            outcome = await service.test_source(SecretBox(ctx.settings.secret_key), source)
            deps.append(
                Check(
                    label, OK if outcome.ok else FAIL, "responde" if outcome.ok else "no responde"
                )
            )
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
        limits=("Solo probado con un grafo ficticio (BLOQUEOS, M12)",),
    )
