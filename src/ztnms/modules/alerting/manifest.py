"""Manifest of the ``alerting`` module: rules, alerts and events (M7, ADR-036)."""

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
    from ztnms.modules.alerting.routes import pages

    return pages


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.alerting.routes import api

    return api


async def _evaluate(ctx: WorkerContext) -> None:
    from ztnms.modules.alerting.worker import evaluate

    await evaluate(ctx)


async def _diagnose(ctx: WorkerContext) -> None:
    from ztnms.modules.alerting.diagnosis_worker import diagnose

    await diagnose(ctx)


async def _trapd(ctx: WorkerContext) -> None:
    from ztnms.modules.alerting.trapd_worker import trapd

    await trapd(ctx)


async def _selfcheck(ctx):  # type: ignore[no-untyped-def]
    from ztnms.modules.alerting.selfcheck import check

    return await check(ctx)


MODULE = ModuleManifest(
    selfcheck=_selfcheck,
    name="alerting",
    version="1.0.0",
    description="Alertas por umbral con histéresis, eventos y receptor de traps (v2c).",
    kind=ModuleKind.FEATURE,
    depends_on=("discovery",),
    router=_pages,
    api_router=_api,
    templates=_HERE / "templates",
    menu=(MenuEntry("Alertas", "/m/alerting/", UserRole.VIEWER),),
    permissions={
        "alerting.view": UserRole.VIEWER,
        "alerting.ack": UserRole.OPERATOR,
        "alerting.rules": UserRole.ADMIN,
    },
    workers=(
        WorkerSpec("evaluator", ProcessRole.WORKER, _evaluate),
        WorkerSpec("diagnosis", ProcessRole.WORKER, _diagnose),
        WorkerSpec("trapd", ProcessRole.TRAPD, _trapd),
    ),
)
