"""Manifest of the ``alerting`` module: rules, alerts and events (M7, ADR-036)."""

from pathlib import Path

from ztnms.core.modules import ModuleKind, ModuleManifest

_HERE = Path(__file__).resolve().parent

MODULE = ModuleManifest(
    name="alerting",
    version="1.0.0",
    description="Alertas por umbral con histéresis, eventos y receptor de traps (v2c).",
    kind=ModuleKind.FEATURE,
    depends_on=("discovery",),
    templates=_HERE / "templates",
)
