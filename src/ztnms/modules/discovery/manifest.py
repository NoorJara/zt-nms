"""Manifest of the ``discovery`` module: add nodes and identify them (fingerprint)."""

from pathlib import Path

from ztnms.core.modules import MenuEntry, ModuleKind, ModuleManifest
from ztnms.core.roles import UserRole

_HERE = Path(__file__).resolve().parent


def _pages():  # type: ignore[no-untyped-def]
    from ztnms.modules.discovery.routes import pages

    return pages


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.discovery.routes import api

    return api


MODULE = ModuleManifest(
    name="discovery",
    version="1.0.0",
    description="Alta de nodos e identificación (fingerprint) con perfiles YAML por vendor.",
    kind=ModuleKind.FEATURE,
    depends_on=("snmp",),
    router=_pages,
    api_router=_api,
    templates=_HERE / "templates",
    menu=(MenuEntry("Agregar nodo", "/m/discovery/nodes/new", UserRole.OPERATOR),),
    permissions={"discovery.add_node": UserRole.OPERATOR},
)
