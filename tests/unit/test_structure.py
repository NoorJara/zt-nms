"""The package layout must follow docs/ARCHITECTURE.md section 3."""

import importlib

import pytest

ARCHITECTURE_MODULES = [
    "core",
    "mibdb",
    "snmp",
    "discovery",
    "profiles",
    "poller",
    "trapd",
    "alerting",
    "topology",
    "api",
    "ai",
    "importers",
]


@pytest.mark.parametrize("name", ARCHITECTURE_MODULES)
def test_module_is_importable(name: str) -> None:
    module = importlib.import_module(f"ztnms.{name}")
    assert module.__doc__
