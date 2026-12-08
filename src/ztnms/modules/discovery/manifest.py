"""Manifest of the ``discovery`` module: add nodes and identify them (fingerprint)."""

from pathlib import Path

from ztnms.core.modules import (
    MenuEntry,
    ModuleKind,
    ModuleManifest,
    PipelineStage,
    ProcessRole,
    StageContext,
    StageOutcome,
    WorkerContext,
    WorkerSpec,
)
from ztnms.core.roles import UserRole

_HERE = Path(__file__).resolve().parent


def _pages():  # type: ignore[no-untyped-def]
    from ztnms.modules.discovery.routes import pages

    return pages


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.discovery.routes import api

    return api


async def _identify(ctx: StageContext) -> StageOutcome:
    from ztnms.modules.discovery.stages import identify_stage

    return await identify_stage(ctx)


async def _discover(ctx: StageContext) -> StageOutcome:
    from ztnms.modules.discovery.stages import discover_stage

    return await discover_stage(ctx)


async def _catalog(ctx: StageContext) -> StageOutcome:
    from ztnms.modules.discovery.stages import catalog_stage

    return await catalog_stage(ctx)


async def _status(ctx: WorkerContext) -> None:
    from ztnms.modules.discovery.status import status_check

    await status_check(ctx)


async def _oid_probes(ctx: WorkerContext) -> None:
    from ztnms.modules.discovery.oid_probe import worker

    await worker(ctx)


async def _selfcheck(ctx):  # type: ignore[no-untyped-def]
    from ztnms.modules.discovery.selfcheck import check

    return await check(ctx)


MODULE = ModuleManifest(
    selfcheck=_selfcheck,
    name="discovery",
    version="1.0.0",
    description="Alta de nodos e identificación (fingerprint) con perfiles YAML por vendor.",
    kind=ModuleKind.FEATURE,
    depends_on=("snmp",),
    router=_pages,
    api_router=_api,
    templates=_HERE / "templates",
    menu=(
        MenuEntry("Agregar nodo", "/m/discovery/nodes/new", UserRole.OPERATOR),
        MenuEntry("Importar", "/m/discovery/bulk", UserRole.OPERATOR),
    ),
    permissions={
        "discovery.add_node": UserRole.OPERATOR,
        "discovery.legacy_fetch": UserRole.ADMIN,  # reads a server the operator typed: admins only
    },
    workers=(
        WorkerSpec("status_check", ProcessRole.WORKER, _status),
        WorkerSpec("oid_probes", ProcessRole.WORKER, _oid_probes),
    ),
    pipeline_stages=(
        PipelineStage("identify", "Identificar", 10, _identify),
        PipelineStage("discover", "Descubrir", 20, _discover, depends_on=("identify",)),
        PipelineStage("catalog", "Catálogo", 30, _catalog, depends_on=("discover",)),
    ),
)
