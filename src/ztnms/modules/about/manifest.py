"""Manifest of the ``about`` module (ARCHITECTURE section 3.1)."""

from pathlib import Path

from ztnms.core.modules import MenuEntry, ModuleKind, ModuleManifest
from ztnms.core.roles import UserRole

_HERE = Path(__file__).resolve().parent


def _pages():  # type: ignore[no-untyped-def]
    from ztnms.modules.about.routes import pages

    return pages


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.about.routes import api

    return api


async def _selfcheck(ctx):  # type: ignore[no-untyped-def]
    from ztnms.modules.about.selfcheck import check

    return await check(ctx)


MODULE = ModuleManifest(
    selfcheck=_selfcheck,
    name="about",
    version="1.0.0",
    description="Versión, módulos activos, estado e historial de versiones instaladas.",
    kind=ModuleKind.FEATURE,
    router=_pages,
    api_router=_api,
    templates=_HERE / "templates",
    menu=(MenuEntry("Acerca de", "/m/about/", UserRole.VIEWER),),
    migrations=_HERE / "migrations" / "versions",
    permissions={"about.view": UserRole.VIEWER},
)
