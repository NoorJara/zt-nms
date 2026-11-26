"""ADR-024: zt-nms has no templates.

Profiles say HOW to understand a device, the catalog shows what the device really has, and
policies/configuration only say HOW and WHEN to collect. No policy or configuration may contain
lists of OIDs or metrics per device type."""

import re
import typing
from enum import Enum
from pathlib import Path

import pytest
from pydantic import SecretStr

from ztnms.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]
NUMERIC_OID = re.compile(r"(?<![\d.])(?:1\.3\.6\.1|1\.0\.8802)(?:\.\d+){2,}")
FORBIDDEN_NAMES = re.compile(r"oid|metric|mib|counter|template", re.IGNORECASE)

# Configuration artifacts: env, deployment, packaging, policies, validations (now and future).
CONFIG_GLOBS = [
    ".env.example",
    "docker-compose*.yml",
    "packaging/**/*",
    "policies/**/*",
    "validations/**/*",
    "alerts/**/*",
    "src/**/*.yaml",
    "src/**/*.yml",
    "src/**/*.json",
    "src/**/*.toml",
]


def config_files() -> list[Path]:
    files: set[Path] = set()
    for pattern in CONFIG_GLOBS:
        files.update(p for p in ROOT.glob(pattern) if p.is_file())
    return sorted(files)


def test_config_files_exist_to_be_checked() -> None:
    names = {p.name for p in config_files()}
    assert {".env.example", "docker-compose.yml", "install.sh"} <= names


@pytest.mark.parametrize("path", config_files(), ids=lambda p: str(p.relative_to(ROOT)))
def test_no_oids_in_configuration(path: Path) -> None:
    """OIDs belong to vendor profiles (how to understand a device), never to configuration."""
    found = NUMERIC_OID.findall(path.read_text(encoding="utf-8", errors="ignore"))
    assert not found, (
        f"{path.relative_to(ROOT)} contains OIDs {found[:3]}: move that knowledge to a profile"
    )


# Settings that are structured on purpose. ``loop_trap_profiles`` (M17) maps the operator's own trap
# OIDs to loop-signal kinds (protection, MAC move, storm, recovery) per profile name: an EVENT
# signal vocabulary supplied by the operator, never metrics or OIDs to collect (ADR-024 holds).
# It is a JSON object in the environment. Adding a name here needs the same justification.
STRUCTURED_ON_PURPOSE = {"loop_trap_profiles": dict[str, dict[str, str]]}


def test_environment_configuration_is_scalar_and_has_no_metric_fields() -> None:
    allowed = (str, int, float, bool, SecretStr)
    for name, field in Settings.model_fields.items():
        assert not FORBIDDEN_NAMES.search(name), f"setting {name!r} looks like a metric/OID list"
        if name in STRUCTURED_ON_PURPOSE:
            assert field.annotation == STRUCTURED_ON_PURPOSE[name], name
            continue
        annotation = field.annotation
        args = typing.get_args(annotation) or (annotation,)
        for arg in args:
            if arg is type(None):
                continue
            assert isinstance(arg, type), f"setting {name!r} has a non-scalar type {annotation!r}"
            assert issubclass(arg, allowed) or issubclass(arg, Enum), (
                f"setting {name!r} must be scalar, got {annotation!r}"
            )


def test_policy_schema_admits_no_oids_or_metrics() -> None:
    from ztnms.core import policy

    model = policy.PolicySettings
    assert model.model_config.get("extra") == "forbid"
    for name, field in model.model_fields.items():
        assert not FORBIDDEN_NAMES.search(name), (
            f"policy field {name!r} would make policies templates"
        )
        # scalars only: a list/dict field could smuggle a per-device selection
        assert "list" not in str(field.annotation), name
        assert "dict" not in str(field.annotation), name


def test_profiles_do_not_select_what_to_monitor() -> None:
    """Profiles describe how to understand a device; they have no per-device metric selection."""
    from ztnms.modules.discovery.profiles import Profile

    assert not {"metrics", "monitor", "items", "template"} & set(Profile.model_fields)
