"""Module contract (ARCHITECTURE section 3.1) and loader.

A module is a package ``ztnms.modules.<name>`` whose ``manifest.py`` exposes ``MODULE``, a
:class:`ModuleManifest`. Only :func:`load_modules` imports modules; nothing else in the core does.
This is a simple contract, not a plugin framework.
"""

from __future__ import annotations

import importlib
import re
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ztnms.core.roles import UserRole

if TYPE_CHECKING:
    from fastapi import APIRouter
    from pydantic_settings import BaseSettings
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from ztnms.core.bus import Bus

MODULES_PACKAGE = "ztnms.modules"
MODULES_DIR = Path(__file__).resolve().parent.parent / "modules"
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")


class ModuleLoadError(Exception):
    """Raised at startup when ZTNMS_MODULES cannot be satisfied. The message says what to fix."""


class ModuleKind(StrEnum):
    FEATURE = "feature"
    SOURCE_ADAPTER = "source_adapter"


class ProcessRole(StrEnum):
    """Process roles that run module workers (ZTNMS_ROLE)."""

    POLLER = "poller"
    TRAPD = "trapd"
    WORKER = "worker"


@dataclass(frozen=True, slots=True)
class MenuEntry:
    label: str
    path: str  # absolute path, usually under /m/<module>/
    min_role: UserRole = UserRole.VIEWER


@dataclass(frozen=True, slots=True)
class WorkerContext:
    """What a worker receives: its settings, a session factory and the bus (``core.bus``).

    ``db`` and ``bus`` are ``None`` only in unit tests that build a context by hand.
    """

    module: str
    settings: Any
    db: async_sessionmaker[AsyncSession] | None = None
    bus: Bus | None = None


WorkerFactory = Callable[[WorkerContext], Coroutine[Any, Any, None]]


@dataclass(frozen=True, slots=True)
class WorkerSpec:
    name: str
    process_role: ProcessRole
    factory: WorkerFactory


# --- Topology overlay layers (ARCHITECTURE section 3.4) --------------------------------------


class LayerStatus(StrEnum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"
    UNKNOWN = "unknown"


class LayerTarget(StrEnum):
    NODE = "node"
    LINK = "link"


@dataclass(frozen=True, slots=True)
class LayerValue:
    """Value of a layer for one node or link.

    ``fields`` holds label/value pairs for the detail panel; for links, keys ``"a"`` and ``"b"`` may
    hold per-end mappings.
    """

    status: LayerStatus = LayerStatus.UNKNOWN
    badge: str | None = None
    fields: Mapping[str, Any] = field(default_factory=dict)
    as_of: datetime | None = None


LayerProvider = Callable[["AsyncSession", Sequence[int]], Awaitable[Mapping[int, LayerValue]]]


@dataclass(frozen=True, slots=True)
class TopologyLayer:
    key: str  # "<module>.<layer>"
    label: str
    applies_to: frozenset[LayerTarget]
    provider: LayerProvider
    min_role: UserRole = UserRole.VIEWER
    default_on: bool = False


PostMigrateHook = Callable[["async_sessionmaker[AsyncSession]", Any], Awaitable[None]]


# --- Onboarding pipeline stages (ARCHITECTURE section 4.9) -------------------------------------


class StageStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    OK = "ok"
    FAILED = "failed"
    SKIPPED = "skipped"  # turned off by the node's policy
    BLOCKED = "blocked"  # a stage it depends on failed


@dataclass(frozen=True, slots=True)
class StageContext:
    """What a stage receives. ``policy`` is the node's ``core.policy.EffectivePolicy``."""

    node_id: int
    db: async_sessionmaker[AsyncSession]
    settings: Any
    policy: Any


@dataclass(frozen=True, slots=True)
class StageOutcome:
    status: StageStatus  # OK, FAILED or SKIPPED
    reason: str | None = None
    result: Mapping[str, Any] = field(default_factory=dict)


StageRunner = Callable[[StageContext], Awaitable[StageOutcome]]


@dataclass(frozen=True, slots=True)
class PipelineStage:
    """One idempotent stage. ``enabled(policy)`` False -> skipped "por política"."""

    name: str  # unique across modules, e.g. "identify"
    label: str  # Spanish, for the web
    order: int  # execution order (lower first)
    run: StageRunner
    depends_on: tuple[str, ...] = ()
    enabled: Callable[[Any], bool] | None = None


# --- Manifest ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ModuleManifest:
    name: str
    version: str
    description: str
    kind: ModuleKind = ModuleKind.FEATURE
    depends_on: tuple[str, ...] = ()
    # Page routes (HTMX), mounted at /m/<name>; REST routes mounted at /api/v1/<name>.
    router: Callable[[], APIRouter] | None = None
    api_router: Callable[[], APIRouter] | None = None
    api_prefix: str | None = None  # REST prefix under /api/v1 when it differs from the name
    # More REST routers of the module, each under its own /api/v1/<prefix> (a module that adds a
    # sub-resource to POPs and nodes: "pops" -> /api/v1/pops/{nemonico}/transport).
    extra_api: tuple[tuple[str, Callable[[], APIRouter]], ...] = ()
    templates: Path | None = None
    menu: tuple[MenuEntry, ...] = ()
    migrations: Path | None = None  # Alembic versions dir; branch label = name
    workers: tuple[WorkerSpec, ...] = ()
    permissions: Mapping[str, UserRole] = field(default_factory=dict)  # "<name>.<perm>" -> min role
    settings: type[BaseSettings] | None = None  # env prefix ZTNMS_<NAME>_
    topology_layers: tuple[TopologyLayer, ...] = ()
    # Idempotent seed data loaded by `ztnms migrate` after all migrations (e.g. built-in MIBs).
    post_migrate: PostMigrateHook | None = None
    # Onboarding pipeline stages this module contributes (ARCHITECTURE 4.9; from M4).
    pipeline_stages: tuple[PipelineStage, ...] = ()
    # What the module says about itself (ADR-108); see ``core.diagnostics``.
    selfcheck: Callable[[Any], Awaitable[Any]] | None = None


@dataclass(frozen=True, slots=True)
class LoadedModules:
    """Active modules in dependency order (dependencies first)."""

    modules: tuple[ModuleManifest, ...]

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(m.name for m in self.modules)

    def get(self, name: str) -> ModuleManifest | None:
        return next((m for m in self.modules if m.name == name), None)

    @property
    def menu(self) -> tuple[tuple[ModuleManifest, MenuEntry], ...]:
        return tuple((m, entry) for m in self.modules for entry in m.menu)

    @property
    def permissions(self) -> dict[str, UserRole]:
        return {perm: role for m in self.modules for perm, role in m.permissions.items()}

    @property
    def topology_layers(self) -> tuple[TopologyLayer, ...]:
        return tuple(layer for m in self.modules for layer in m.topology_layers)

    @property
    def pipeline_stages(self) -> tuple[PipelineStage, ...]:
        """Stages of the active modules in execution order."""
        stages = [st for m in self.modules for st in m.pipeline_stages]
        return tuple(sorted(stages, key=lambda st: (st.order, st.name)))

    def workers_for(self, role: ProcessRole) -> tuple[tuple[ModuleManifest, WorkerSpec], ...]:
        return tuple((m, w) for m in self.modules for w in m.workers if w.process_role is role)


def parse_module_list(value: str) -> tuple[str, ...]:
    """``"a, b,,c"`` -> ``("a", "b", "c")`` (order kept, duplicates removed)."""
    seen: dict[str, None] = {}
    for part in value.split(","):
        name = part.strip()
        if name:
            seen[name] = None
    return tuple(seen)


def _import_manifest(name: str) -> ModuleManifest:
    if not _NAME_RE.match(name):
        raise ModuleLoadError(f"invalid module name {name!r} in ZTNMS_MODULES")
    module_path = f"{MODULES_PACKAGE}.{name}.manifest"
    try:
        mod = importlib.import_module(module_path)
    except ModuleNotFoundError as exc:
        if exc.name in (f"{MODULES_PACKAGE}.{name}", module_path):
            raise ModuleLoadError(
                f"module {name!r} in ZTNMS_MODULES does not exist or has no manifest.py"
            ) from None
        raise ModuleLoadError(f"module {name!r} failed to import: {exc}") from exc
    manifest = getattr(mod, "MODULE", None)
    if not isinstance(manifest, ModuleManifest):
        raise ModuleLoadError(f"{module_path}.MODULE must be a ModuleManifest")
    if manifest.name != name:
        raise ModuleLoadError(f"{module_path}: MODULE.name is {manifest.name!r}, expected {name!r}")
    return manifest


def _validate(manifest: ModuleManifest) -> None:
    name = manifest.name
    for perm in manifest.permissions:
        if not perm.startswith(f"{name}."):
            raise ModuleLoadError(f"module {name!r}: permission {perm!r} must start with '{name}.'")
    for entry in manifest.menu:
        if not entry.path.startswith("/"):
            raise ModuleLoadError(f"module {name!r}: menu path {entry.path!r} must be absolute")
    for layer in manifest.topology_layers:
        if not layer.key.startswith(f"{name}."):
            raise ModuleLoadError(
                f"module {name!r}: layer key {layer.key!r} must start with '{name}.'"
            )
        if not layer.applies_to:
            raise ModuleLoadError(f"module {name!r}: layer {layer.key!r} applies to nothing")
    if manifest.migrations is not None and not manifest.migrations.is_dir():
        raise ModuleLoadError(f"module {name!r}: migrations dir {manifest.migrations} not found")
    if manifest.templates is not None and not manifest.templates.is_dir():
        raise ModuleLoadError(f"module {name!r}: templates dir {manifest.templates} not found")


def _dependency_order(manifests: Mapping[str, ModuleManifest]) -> list[ModuleManifest]:
    ordered: list[ModuleManifest] = []
    state: dict[str, int] = {}  # 1 = visiting, 2 = done

    def visit(name: str, chain: tuple[str, ...]) -> None:
        if state.get(name) == 2:
            return
        if state.get(name) == 1:
            raise ModuleLoadError(f"module dependency cycle: {' -> '.join((*chain, name))}")
        state[name] = 1
        for dep in manifests[name].depends_on:
            if dep not in manifests:
                raise ModuleLoadError(
                    f"module {name!r} depends on {dep!r}, which is not in ZTNMS_MODULES"
                )
            visit(dep, (*chain, name))
        state[name] = 2
        ordered.append(manifests[name])

    for name in manifests:
        visit(name, ())
    return ordered


def load_modules(names: Iterable[str]) -> LoadedModules:
    """Import, validate and order the given modules. Raises :class:`ModuleLoadError`."""
    manifests: dict[str, ModuleManifest] = {}
    for name in names:
        manifest = _import_manifest(name)
        _validate(manifest)
        manifests[name] = manifest

    ordered = _dependency_order(manifests)

    stage_names = [st.name for m in ordered for st in m.pipeline_stages]
    dup = {n for n in stage_names if stage_names.count(n) > 1}
    if dup:
        raise ModuleLoadError(f"duplicate pipeline stage(s) {sorted(dup)}")
    for m in ordered:
        for st in m.pipeline_stages:
            for dep in st.depends_on:
                if dep not in stage_names:
                    raise ModuleLoadError(
                        f"module {m.name!r}: stage {st.name!r} depends on stage {dep!r}, "
                        "which no active module provides"
                    )

    seen_layers: set[str] = set()
    for m in ordered:
        for layer in m.topology_layers:
            if layer.key in seen_layers:
                raise ModuleLoadError(f"duplicate topology layer key {layer.key!r}")
            seen_layers.add(layer.key)
    return LoadedModules(tuple(ordered))


def module_migration_dirs() -> dict[str, Path]:
    """Migration dirs of ALL installed modules, found on disk without importing them.

    Alembic must know every branch that may be recorded in the database (also of modules that are
    now disabled), but only the active modules' branches are upgraded.
    """
    dirs: dict[str, Path] = {}
    if MODULES_DIR.is_dir():
        for child in sorted(MODULES_DIR.iterdir()):
            versions = child / "migrations" / "versions"
            if child.is_dir() and versions.is_dir():
                dirs[child.name] = versions
    return dirs
