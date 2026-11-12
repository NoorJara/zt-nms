"""Manifest of the ``discovery`` module: add nodes and identify them (fingerprint)."""

from pathlib import Path

from ztnms.core.modules import (
    MenuEntry,
    ModuleKind,
    ModuleManifest,
    PipelineStage,
    StageContext,
    StageOutcome,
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


MODULE = ModuleManifest(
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
        MenuEntry("Alta masiva", "/m/discovery/bulk", UserRole.OPERATOR),
    ),
    permissions={"discovery.add_node": UserRole.OPERATOR},
    pipeline_stages=(
        PipelineStage("identify", "Identificar", 10, _identify),
        PipelineStage("discover", "Descubrir", 20, _discover, depends_on=("identify",)),
        PipelineStage("catalog", "Catálogo", 30, _catalog, depends_on=("discover",)),
    ),
)
