"""The package layout must follow docs/ARCHITECTURE.md section 3."""

import importlib

import pytest

LAYOUT = [
    "core",
    "web",
    "modules",
    "modules.snmp",
    "modules.cli",
    "modules.mibdb",
    "modules.discovery",
    "modules.poller",
    "modules.trapd",
    "modules.alerting",
    "modules.topology",
    "modules.validators",
    "modules.ai",
    "modules.connectors",
]


@pytest.mark.parametrize("name", LAYOUT)
def test_package_is_importable(name: str) -> None:
    module = importlib.import_module(f"ztnms.{name}")
    assert module.__doc__


def test_core_does_not_import_modules_directly() -> None:
    """Only core/modules.py may reference ztnms.modules (via importlib)."""
    from pathlib import Path

    core = Path(importlib.import_module("ztnms.core").__file__ or "").parent
    offenders = [
        p.name
        for p in core.glob("*.py")
        if p.name != "modules.py" and "ztnms.modules" in p.read_text()
    ]
    assert offenders == []
