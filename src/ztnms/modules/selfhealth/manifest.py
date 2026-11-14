"""Manifest of the ``selfhealth`` module: the monitor of the monitor (M9, ADR-042)."""

from ztnms.core.modules import ModuleKind, ModuleManifest, ProcessRole, WorkerContext, WorkerSpec


async def _collector(ctx: WorkerContext) -> None:
    from ztnms.modules.selfhealth.collector import run

    if ctx.db is None:
        raise RuntimeError("the selfhealth collector needs the database")
    await run(ctx.db, ctx.settings)


MODULE = ModuleManifest(
    name="selfhealth",
    version="1.0.0",
    description="Salud del propio zt-nms: poller, base de datos, traps y discovery (nodo interno).",
    kind=ModuleKind.FEATURE,
    workers=(WorkerSpec("collector", ProcessRole.WORKER, _collector),),
)
