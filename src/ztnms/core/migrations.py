"""Run and check database migrations for the core and the active modules.

The core lives on the Alembic branch ``core``. Each module with migrations has its own branch whose
label is the module name. Alembic is given the version dirs of every installed module (so revisions
recorded by a module that is now disabled still resolve), but only the core and the active modules
are upgraded. Disabling a module never drops its tables.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from ztnms.core.config import Settings
from ztnms.core.modules import LoadedModules, module_migration_dirs

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
CORE_BRANCH = "core"


def alembic_config(settings: Settings) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("path_separator", "os")
    locations = [MIGRATIONS_DIR / "versions", *module_migration_dirs().values()]
    cfg.set_main_option("version_locations", os.pathsep.join(str(p) for p in locations))
    cfg.attributes["settings"] = settings
    cfg.attributes["logging_configured"] = True
    return cfg


def target_branches(modules: LoadedModules) -> list[str]:
    on_disk = module_migration_dirs()
    return [CORE_BRANCH, *(m.name for m in modules.modules if m.name in on_disk)]


def upgrade(settings: Settings, modules: LoadedModules) -> list[str]:
    """Upgrade the core and every active module branch to head. Returns the branches upgraded."""
    cfg = alembic_config(settings)
    branches = target_branches(modules)
    for branch in branches:
        command.upgrade(cfg, f"{branch}@head")
    return branches


@dataclass(frozen=True, slots=True)
class MigrationStatus:
    current: frozenset[str]
    pending: tuple[str, ...]  # branches whose head is not applied

    @property
    def up_to_date(self) -> bool:
        return not self.pending


def _status(conn: Connection, settings: Settings, modules: LoadedModules) -> MigrationStatus:
    script = ScriptDirectory.from_config(alembic_config(settings))
    current = frozenset(MigrationContext.configure(conn).get_current_heads())
    applied: set[str] = set()
    for rev in current:
        applied.update(r.revision for r in script.iterate_revisions(rev, "base"))
    pending = []
    for branch in target_branches(modules):
        head = script.get_revision(f"{branch}@head")
        if head is None or head.revision not in applied:
            pending.append(branch)
    return MigrationStatus(current=current, pending=tuple(pending))


async def migration_status(
    engine: AsyncEngine, settings: Settings, modules: LoadedModules
) -> MigrationStatus:
    async with engine.connect() as conn:
        return await conn.run_sync(_status, settings, modules)
