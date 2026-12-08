"""Optional M15 feature. All tools operate on saved data."""

from pathlib import Path

from ztnms.core.modules import MenuEntry, ModuleKind, ModuleManifest
from ztnms.core.roles import UserRole


def _pages():  # type: ignore[no-untyped-def]
    from ztnms.modules.ai.routes import pages

    return pages


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.ai.routes import api

    return api


async def _selfcheck(ctx):  # type: ignore[no-untyped-def]
    from ztnms.modules.ai.selfcheck import check

    return await check(ctx)


MODULE = ModuleManifest(
    selfcheck=_selfcheck,
    name="ai",
    version="0.2.0",
    description="Anomalías explicables y asistentes de lectura sobre datos guardados.",
    kind=ModuleKind.FEATURE,
    depends_on=("discovery",),
    router=_pages,
    api_router=_api,
    templates=Path(__file__).resolve().parent / "templates",
    menu=(
        MenuEntry("Asistente operacional", "/m/ai/assistant", UserRole.VIEWER),
        MenuEntry("Anomalías", "/m/ai/", UserRole.VIEWER),
        MenuEntry("Entrega de turno", "/m/ai/briefing", UserRole.VIEWER),
        MenuEntry("Motor del asistente", "/m/ai/settings", UserRole.ADMIN),
    ),
    permissions={"ai.view": UserRole.VIEWER, "ai.configure": UserRole.ADMIN},
)
