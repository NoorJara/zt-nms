"""Manifest of the ``validators`` module: site / node validator (minimal, ADR-033)."""

from pathlib import Path

from ztnms.core.modules import MenuEntry, ModuleKind, ModuleManifest
from ztnms.core.roles import UserRole

_HERE = Path(__file__).resolve().parent


def _pages():  # type: ignore[no-untyped-def]
    from ztnms.modules.validators.routes import pages

    return pages


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.validators.routes import api

    return api


async def _selfcheck(ctx):  # type: ignore[no-untyped-def]
    from ztnms.modules.validators.selfcheck import check

    return await check(ctx)


MODULE = ModuleManifest(
    selfcheck=_selfcheck,
    name="validators",
    version="1.0.0",
    description="Validador de sitio y nodo: lecturas SNMP en vivo + vecinos LLDP (por CLI).",
    kind=ModuleKind.FEATURE,
    depends_on=("topology",),
    router=_pages,
    api_router=_api,
    api_prefix="validate",
    templates=_HERE / "templates",
    menu=(MenuEntry("Validador", "/m/validators/", UserRole.OPERATOR),),
    # live SNMP reads with the inventory credentials: the operator, not the viewer (ADR-030)
    permissions={"validators.view": UserRole.OPERATOR},
)
