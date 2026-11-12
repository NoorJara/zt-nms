"""Manifest of the ``mibdb`` module: compiled MIB database, import and OID/name resolution."""

from pathlib import Path

from ztnms.core.modules import ModuleKind, ModuleManifest
from ztnms.core.roles import UserRole

_HERE = Path(__file__).resolve().parent


async def _post_migrate(factory, settings):  # type: ignore[no-untyped-def]
    from ztnms.modules.mibdb.store import load_builtin

    await load_builtin(factory, settings)


MODULE = ModuleManifest(
    name="mibdb",
    version="1.0.0",
    description=(
        "Base de MIBs compiladas (pysmi), importación de MIBs de vendor y resolución OID↔nombre."
    ),
    kind=ModuleKind.FEATURE,
    migrations=_HERE / "migrations" / "versions",
    permissions={"mibdb.view": UserRole.VIEWER, "mibdb.import": UserRole.ADMIN},
    post_migrate=_post_migrate,
)
