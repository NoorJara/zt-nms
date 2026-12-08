"""Manifest of the ``snmp`` source adapter (ARCHITECTURE sections 3.1 and 3.2)."""

from pathlib import Path

from ztnms.core.modules import ModuleKind, ModuleManifest
from ztnms.core.roles import UserRole

_HERE = Path(__file__).resolve().parent


def _pages():  # type: ignore[no-untyped-def]
    from ztnms.modules.snmp.routes import pages

    return pages


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.snmp.routes import api

    return api


async def _selfcheck(ctx):  # type: ignore[no-untyped-def]
    from ztnms.modules.snmp.selfcheck import check

    return await check(ctx)


MODULE = ModuleManifest(
    selfcheck=_selfcheck,
    name="snmp",
    version="1.0.0",
    description="Adaptador SNMP v2c/v3: consultas de solo lectura y prueba de credenciales.",
    kind=ModuleKind.SOURCE_ADAPTER,
    router=_pages,
    api_router=_api,
    templates=_HERE / "templates",
    permissions={"snmp.test": UserRole.OPERATOR},
)
