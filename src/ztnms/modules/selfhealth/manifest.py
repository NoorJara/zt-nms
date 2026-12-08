"""Manifest of the ``selfhealth`` module: the monitor of the monitor (M9, ADR-042)."""

from pathlib import Path

from ztnms.core.modules import (
    MenuEntry,
    ModuleKind,
    ModuleManifest,
    ProcessRole,
    WorkerContext,
    WorkerSpec,
)
from ztnms.core.roles import UserRole

_HERE = Path(__file__).resolve().parent


def _pages():  # type: ignore[no-untyped-def]
    from ztnms.modules.selfhealth.routes import pages

    return pages


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.selfhealth.routes import api

    return api


async def _collector(ctx: WorkerContext) -> None:
    from ztnms.modules.selfhealth.collector import run

    if ctx.db is None:
        raise RuntimeError("the selfhealth collector needs the database")
    await run(ctx.db, ctx.settings)


async def _selfcheck(ctx):  # type: ignore[no-untyped-def]
    from ztnms.modules.selfhealth.selfcheck import check

    return await check(ctx)


MODULE = ModuleManifest(
    selfcheck=_selfcheck,
    name="selfhealth",
    version="1.0.0",
    description="Salud del propio zt-nms: poller, base de datos, traps y discovery (nodo interno).",
    kind=ModuleKind.FEATURE,
    router=_pages,
    api_router=_api,
    templates=_HERE / "templates",
    menu=(MenuEntry("Sistema", "/m/selfhealth/", UserRole.VIEWER),),
    api_prefix="system",
    permissions={
        "selfhealth.view": UserRole.VIEWER,
        "selfhealth.probe": UserRole.OPERATOR,  # opens connections to dependencies and devices
    },
    workers=(WorkerSpec("collector", ProcessRole.WORKER, _collector),),
)
