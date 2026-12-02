"""The ``diagnosis`` worker: runs the diagnoses that alarms of silent nodes queued (ADR-095).

It lives in the worker process, so a diagnosis happens whether or not the web or the chat are open.
It needs the ``cli`` module (the executor opens the node's routes); without it the alarm simply has
no automatic diagnosis and this worker idles. With the ``datasources`` module, the report of each
such alarm is also correlated with the transport map (ADR-097)."""

from __future__ import annotations

import asyncio
import time

from ztnms.core import diagnosis as store
from ztnms.core.logging import get_logger
from ztnms.core.models import NodeDiagnosis
from ztnms.core.modules import WorkerContext

log = get_logger("ztnms.diagnosis")
INTERVAL_S = 3
REFRESH_S = 30


async def diagnose(ctx: WorkerContext) -> None:
    if ctx.db is None:
        raise RuntimeError("the diagnosis worker needs the database")
    if "cli" not in ctx.settings.module_names:
        log.info("diagnosis_idle", reason="the cli module is not enabled")
        await asyncio.Event().wait()
    from ztnms.modules.cli import diagnosis as executor

    correlate = "datasources" in ctx.settings.module_names
    refreshed = 0.0
    log.info("diagnosis_ready", correlation=correlate)
    while True:
        try:
            if correlate and time.monotonic() - refreshed >= REFRESH_S:
                from ztnms.modules.alerting import correlation_gather

                refreshed = time.monotonic()
                await correlation_gather.refresh_open(ctx.db, ctx.settings)
            async with ctx.db() as db:
                row = await store.claim_next(db)
                claimed = row.id if row is not None else None
                await db.commit()
            if claimed is None:
                await asyncio.sleep(INTERVAL_S)
                continue
            try:
                await executor.run(ctx.db, ctx.settings, claimed)
                refreshed = 0.0  # the new diagnosis is correlated at the next turn
            except Exception as exc:  # one bad diagnosis never stops the queue
                log.warning("diagnosis_failed", diagnosis_id=claimed, error=type(exc).__name__)
                async with ctx.db() as db:
                    row = await db.get(NodeDiagnosis, claimed)
                    if row is not None and row.status == "running":
                        await store.finish(
                            db, row, attempts=row.attempts or [], checks=row.checks or {},
                            reached_by=None, node_state="unknown", failed=True,
                            conclusion="El diagnóstico automático no pudo completarse; el estado "
                            "actual del nodo es desconocido.",
                        )  # fmt: skip
                        await db.commit()
        except Exception as exc:
            log.warning("diagnosis_loop_error", error=type(exc).__name__)
            await asyncio.sleep(INTERVAL_S)
