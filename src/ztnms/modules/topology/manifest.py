"""Manifest of the ``topology`` module: LLDP neighbourhoods by CLI (M5), map (M5b)."""

from pathlib import Path

from ztnms.core.modules import (
    ModuleKind,
    ModuleManifest,
    PipelineStage,
    ProcessRole,
    StageContext,
    StageOutcome,
    WorkerContext,
    WorkerSpec,
)
from ztnms.core.policy import Category
from ztnms.core.roles import UserRole

_HERE = Path(__file__).resolve().parent


def _pages():  # type: ignore[no-untyped-def]
    from ztnms.modules.topology.routes import pages

    return pages


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.topology.routes import api

    return api


async def _lldp(ctx: StageContext) -> StageOutcome:
    from ztnms.modules.topology.stage import lldp_stage

    return await lldp_stage(ctx)


async def _refresh(ctx: WorkerContext) -> None:
    from ztnms.modules.topology.worker import lldp_refresh

    await lldp_refresh(ctx)


MODULE = ModuleManifest(
    name="topology",
    version="1.0.0",
    description="Vecinos LLDP descubiertos por CLI (SSH/Telnet), nunca por SNMP (ADR-033).",
    kind=ModuleKind.FEATURE,
    depends_on=("discovery", "cli"),
    router=_pages,
    api_router=_api,
    templates=_HERE / "templates",
    # No tab of its own (ADR-033): neighbours are reached from the node page and the validator;
    # M5b adds the "Topología" tab.
    permissions={
        "topology.view": UserRole.VIEWER,
        "topology.refresh": UserRole.OPERATOR,
    },
    workers=(WorkerSpec("lldp_refresh", ProcessRole.WORKER, _refresh),),
    pipeline_stages=(
        PipelineStage(
            "lldp",
            "LLDP",
            40,
            _lldp,
            depends_on=("identify",),
            enabled=lambda policy: policy.part_enabled(Category.LLDP),
        ),
    ),
)
