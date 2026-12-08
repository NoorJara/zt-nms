"""Manifest of the ``poller`` module: scheduled SNMP collection of the items the operator
activated (ADR-035). It is a worker only: pages live where the data is shown."""

from ztnms.core.modules import ModuleKind, ModuleManifest, ProcessRole, WorkerContext, WorkerSpec


async def _poller(ctx: WorkerContext) -> None:
    from ztnms.modules.poller.worker import poller

    await poller(ctx)


async def _selfcheck(ctx):  # type: ignore[no-untyped-def]
    from ztnms.modules.poller.selfcheck import check

    return await check(ctx)


MODULE = ModuleManifest(
    selfcheck=_selfcheck,
    name="poller",
    version="1.0.0",
    description="Poller SNMP: recolecta los ítems activados y guarda las series de tiempo.",
    kind=ModuleKind.FEATURE,
    depends_on=("discovery",),
    workers=(WorkerSpec("poller", ProcessRole.POLLER, _poller),),
)
