"""Manifest of the ``alerting`` module: rules, alerts and events (M7, ADR-036)."""

from pathlib import Path

from ztnms.core.modules import ModuleKind, ModuleManifest, ProcessRole, WorkerContext, WorkerSpec

_HERE = Path(__file__).resolve().parent


async def _evaluate(ctx: WorkerContext) -> None:
    from ztnms.modules.alerting.worker import evaluate

    await evaluate(ctx)


async def _trapd(ctx: WorkerContext) -> None:
    from ztnms.modules.alerting.trapd_worker import trapd

    await trapd(ctx)


MODULE = ModuleManifest(
    name="alerting",
    version="1.0.0",
    description="Alertas por umbral con histéresis, eventos y receptor de traps (v2c).",
    kind=ModuleKind.FEATURE,
    depends_on=("discovery",),
    templates=_HERE / "templates",
    workers=(
        WorkerSpec("evaluator", ProcessRole.WORKER, _evaluate),
        WorkerSpec("trapd", ProcessRole.TRAPD, _trapd),
    ),
)
