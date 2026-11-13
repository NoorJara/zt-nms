"""Module contract and loader (ARCHITECTURE sections 3.1 and 3.4)."""

import sys
import types
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any

import pytest

from ztnms.core.modules import (
    LayerStatus,
    LayerTarget,
    LayerValue,
    MenuEntry,
    ModuleLoadError,
    ModuleManifest,
    ProcessRole,
    TopologyLayer,
    WorkerSpec,
    load_modules,
    parse_module_list,
)
from ztnms.core.roles import UserRole

Register = Callable[[ModuleManifest | object, str | None], None]


@pytest.fixture
def register() -> Iterator[Register]:
    """Install fake ``ztnms.modules.<name>.manifest`` modules in sys.modules."""
    added: list[str] = []

    def _register(manifest: ModuleManifest | object, name: str | None = None) -> None:
        mod_name = name or manifest.name  # type: ignore[union-attr]
        pkg = types.ModuleType(f"ztnms.modules.{mod_name}")
        pkg.__path__ = []
        mod = types.ModuleType(f"ztnms.modules.{mod_name}.manifest")
        mod.MODULE = manifest  # type: ignore[attr-defined]
        for full, obj in ((pkg.__name__, pkg), (mod.__name__, mod)):
            sys.modules[full] = obj
            added.append(full)

    yield _register
    for full in added:
        sys.modules.pop(full, None)


async def _layer_provider(_session: Any, ids: Sequence[int]) -> Mapping[int, LayerValue]:
    return {i: LayerValue(status=LayerStatus.OK, badge="ok") for i in ids}


def manifest(name: str, **kw: Any) -> ModuleManifest:
    return ModuleManifest(name=name, version="0.1.0", description=f"test {name}", **kw)


def test_parse_module_list() -> None:
    assert parse_module_list(" a, b,,a ,c ") == ("a", "b", "c")
    assert parse_module_list("") == ()


def test_load_orders_dependencies_first(register: Register) -> None:
    register(manifest("zt_b", depends_on=("zt_a",)), None)
    register(manifest("zt_a"), None)
    loaded = load_modules(["zt_b", "zt_a"])
    assert loaded.names == ("zt_a", "zt_b")


def test_missing_dependency_is_clear(register: Register) -> None:
    register(manifest("zt_b", depends_on=("zt_a",)), None)
    with pytest.raises(ModuleLoadError, match=r"depends on 'zt_a'.*not in ZTNMS_MODULES"):
        load_modules(["zt_b"])


def test_dependency_cycle(register: Register) -> None:
    register(manifest("zt_a", depends_on=("zt_b",)), None)
    register(manifest("zt_b", depends_on=("zt_a",)), None)
    with pytest.raises(ModuleLoadError, match="cycle"):
        load_modules(["zt_a", "zt_b"])


def test_unknown_module() -> None:
    with pytest.raises(ModuleLoadError, match="does not exist or has no manifest"):
        load_modules(["zt_does_not_exist"])


def test_package_without_manifest() -> None:
    # ztnms.modules.connectors exists but has no manifest.py yet (implemented in M11).
    with pytest.raises(ModuleLoadError, match="has no manifest"):
        load_modules(["connectors"])


@pytest.mark.parametrize("bad", ["A", "1x", "a-b", "x" * 40])
def test_invalid_name(bad: str) -> None:
    with pytest.raises(ModuleLoadError, match="invalid module name"):
        load_modules([bad])


def test_manifest_must_be_a_manifest(register: Register) -> None:
    register(object(), "zt_bad")
    with pytest.raises(ModuleLoadError, match="must be a ModuleManifest"):
        load_modules(["zt_bad"])


def test_manifest_name_must_match(register: Register) -> None:
    register(manifest("zt_other"), "zt_a")
    with pytest.raises(ModuleLoadError, match="expected 'zt_a'"):
        load_modules(["zt_a"])


def test_permissions_must_be_namespaced(register: Register) -> None:
    register(manifest("zt_a", permissions={"view": UserRole.VIEWER}), None)
    with pytest.raises(ModuleLoadError, match=r"must start with 'zt_a\.'"):
        load_modules(["zt_a"])


def test_menu_permissions_and_workers_are_collected(register: Register) -> None:
    async def work(_ctx: Any) -> None:
        return None

    register(
        manifest(
            "zt_a",
            menu=(MenuEntry("A", "/m/zt_a/", UserRole.OPERATOR),),
            permissions={"zt_a.edit": UserRole.OPERATOR},
            workers=(WorkerSpec("w", ProcessRole.WORKER, work),),
        ),
        None,
    )
    loaded = load_modules(["zt_a"])
    assert [e.label for _, e in loaded.menu] == ["A"]
    assert loaded.permissions == {"zt_a.edit": UserRole.OPERATOR}
    assert len(loaded.workers_for(ProcessRole.WORKER)) == 1
    assert loaded.workers_for(ProcessRole.POLLER) == ()


# --- topology layers (extension point defined in M1, ADR-014) ---------------------------------


def _layer(
    key: str, targets: frozenset[LayerTarget] = frozenset({LayerTarget.LINK})
) -> TopologyLayer:
    return TopologyLayer(key=key, label=key, applies_to=targets, provider=_layer_provider)


async def test_topology_layers_are_collected_and_callable(register: Register) -> None:
    register(manifest("zt_a", topology_layers=(_layer("zt_a.status"),)), None)
    loaded = load_modules(["zt_a"])
    (layer,) = loaded.topology_layers
    values = await layer.provider(None, [1, 2])  # type: ignore[arg-type]
    assert values[2].status is LayerStatus.OK


def test_layer_key_must_be_namespaced(register: Register) -> None:
    register(manifest("zt_a", topology_layers=(_layer("status"),)), None)
    with pytest.raises(ModuleLoadError, match="layer key"):
        load_modules(["zt_a"])


def test_layer_must_apply_to_something(register: Register) -> None:
    register(manifest("zt_a", topology_layers=(_layer("zt_a.x", frozenset()),)), None)
    with pytest.raises(ModuleLoadError, match="applies to nothing"):
        load_modules(["zt_a"])


def test_layer_value_defaults() -> None:
    value = LayerValue()
    assert value.status is LayerStatus.UNKNOWN
    assert value.fields == {}


def test_real_about_module_loads() -> None:
    from ztnms.core.modules import module_migration_dirs

    loaded = load_modules(["about"])
    (about,) = loaded.modules
    assert about.migrations is not None
    assert module_migration_dirs()["about"] == about.migrations
    assert [e.path for _, e in loaded.menu] == ["/m/about/"]


async def _stage(_ctx: Any) -> Any:  # pragma: no cover - never run here
    return None


def test_pipeline_stages_are_ordered_and_checked(register: Register) -> None:
    from ztnms.core.modules import PipelineStage
    from ztnms.core.pipeline import dependents

    a = PipelineStage("st_a", "A", 10, _stage)
    b = PipelineStage("st_b", "B", 20, _stage, depends_on=("st_a",))
    c = PipelineStage("st_c", "C", 30, _stage, depends_on=("st_b",))
    register(manifest("zt_s1", pipeline_stages=(c, a)), None)
    register(manifest("zt_s2", pipeline_stages=(b,)), None)
    loaded = load_modules(["zt_s1", "zt_s2"])
    assert [s.name for s in loaded.pipeline_stages] == ["st_a", "st_b", "st_c"]
    assert dependents(loaded.pipeline_stages, ["st_a"]) == {"st_a", "st_b", "st_c"}
    assert dependents(loaded.pipeline_stages, ["st_b"]) == {"st_b", "st_c"}
    with pytest.raises(ModuleLoadError, match="depends on stage 'st_b'"):
        load_modules(["zt_s1"])


def test_duplicate_pipeline_stage(register: Register) -> None:
    from ztnms.core.modules import PipelineStage

    register(manifest("zt_d1", pipeline_stages=(PipelineStage("x", "X", 1, _stage),)), None)
    register(manifest("zt_d2", pipeline_stages=(PipelineStage("x", "X", 2, _stage),)), None)
    with pytest.raises(ModuleLoadError, match="duplicate pipeline stage"):
        load_modules(["zt_d1", "zt_d2"])
