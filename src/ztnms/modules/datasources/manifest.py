"""Manifest of the ``datasources`` module: external read-only data sources (M12, ADR-045)."""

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
    from ztnms.modules.datasources.routes import pages

    return pages


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.datasources.routes import api

    return api


def _pops_api():  # type: ignore[no-untyped-def]
    from ztnms.modules.datasources.routes import pops_api

    return pops_api


def _nodes_api():  # type: ignore[no-untyped-def]
    from ztnms.modules.datasources.routes import nodes_api

    return nodes_api


async def _worker(ctx: WorkerContext) -> None:
    from ztnms.modules.datasources.worker import run

    if ctx.db is None:
        raise RuntimeError("the datasources worker needs the database")
    await run(ctx.db, ctx.settings)


async def _selfcheck(ctx):  # type: ignore[no-untyped-def]
    from ztnms.modules.datasources.selfcheck import check

    return await check(ctx)


MODULE = ModuleManifest(
    selfcheck=_selfcheck,
    name="datasources",
    version="1.0.0",
    description="Fuentes de datos externas de solo lectura (Neo4j hoy; Zabbix y PRTG en M14).",
    kind=ModuleKind.SOURCE_ADAPTER,
    depends_on=(),
    router=_pages,
    api_router=_api,
    extra_api=(("pops", _pops_api), ("nodes", _nodes_api)),
    templates=_HERE / "templates",
    menu=(MenuEntry("Fuentes de datos", "/m/datasources/", UserRole.ADMIN),),
    permissions={
        "datasources.view": UserRole.VIEWER,
        "datasources.manage": UserRole.ADMIN,
    },
    workers=(WorkerSpec("sync", ProcessRole.WORKER, _worker),),
)
