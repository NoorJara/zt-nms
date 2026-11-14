"""Manifest of the ``selfhealth`` module: the monitor of the monitor (M9, ADR-042)."""

from ztnms.core.modules import ModuleKind, ModuleManifest, ProcessRole, WorkerContext, WorkerSpec
from ztnms.core.roles import UserRole


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.selfhealth.routes import api

    return api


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
    api_router=_api,
    api_prefix="system",
    permissions={"selfhealth.view": UserRole.VIEWER},
    workers=(WorkerSpec("collector", ProcessRole.WORKER, _collector),),
)
