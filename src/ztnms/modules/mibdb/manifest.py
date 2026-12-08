"""Manifest of the ``mibdb`` module: compiled MIB database, import and OID/name resolution."""

from pathlib import Path

from ztnms.core.modules import MenuEntry, ModuleKind, ModuleManifest, ProcessRole, WorkerSpec
from ztnms.core.roles import UserRole

_HERE = Path(__file__).resolve().parent


async def _post_migrate(factory, settings):  # type: ignore[no-untyped-def]
    from ztnms.modules.mibdb.store import load_builtin

    await load_builtin(factory, settings)


def _pages():  # type: ignore[no-untyped-def]
    from ztnms.modules.mibdb.routes import pages

    return pages


def _api():  # type: ignore[no-untyped-def]
    from ztnms.modules.mibdb.routes import api

    return api


async def _import_worker(ctx):  # type: ignore[no-untyped-def]
    from ztnms.modules.mibdb.worker import import_worker

    await import_worker(ctx)


async def _selfcheck(ctx):  # type: ignore[no-untyped-def]
    from ztnms.modules.mibdb.selfcheck import check

    return await check(ctx)


MODULE = ModuleManifest(
    selfcheck=_selfcheck,
    name="mibdb",
    version="1.0.0",
    description=(
        "Base de MIBs compiladas (pysmi), importación de MIBs de vendor y resolución OID↔nombre."
    ),
    kind=ModuleKind.FEATURE,
    router=_pages,
    api_router=_api,
    templates=_HERE / "templates",
    menu=(MenuEntry("MIBs", "/m/mibdb/", UserRole.VIEWER),),
    migrations=_HERE / "migrations" / "versions",
    workers=(WorkerSpec("imports", ProcessRole.WORKER, _import_worker),),
    permissions={"mibdb.view": UserRole.VIEWER, "mibdb.import": UserRole.ADMIN},
    post_migrate=_post_migrate,
)
