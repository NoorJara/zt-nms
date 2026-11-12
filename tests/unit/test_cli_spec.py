"""The closed command list (ADR-011, ADR-029): keys only, typed parameters, read verbs only."""

import pytest
from pydantic import ValidationError

from ztnms.core.cli_spec import CliRefusedError, CliSpec, build_command, guard_line
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog


def spec(**overrides: object) -> CliSpec:
    data: dict[str, object] = {
        "read_verb": "display",
        "prompt_regex": r"<\w+>\s*$",
        "config_prompt_regex": r"\[\w+\]\s*$",
        "session_setup": ["screen-length 0 temporary"],
        "allowed": {
            "version": {"command": "display version"},
            "optics": {
                "command": "display transceiver interface {ifname} verbose",
                "params": {"ifname": "interface"},
            },
        },
    }
    data.update(overrides)
    return CliSpec.model_validate(data)


def test_build_command_by_key_and_typed_parameter() -> None:
    s = spec()
    assert build_command(s, "version") == "display version"
    assert (
        build_command(s, "optics", {"ifname": "GigabitEthernet0/0/1"})
        == "display transceiver interface GigabitEthernet0/0/1 verbose"
    )


@pytest.mark.parametrize(
    ("key", "params"),
    [
        ("system-view", None),  # text is not a key
        ("display version", None),
        ("optics", None),  # missing parameter
        ("optics", {"ifname": "Gi0/1; reload"}),
        ("optics", {"ifname": "Gi0/1 | include x"}),
        ("optics", {"ifname": "Gi0/1\nsystem-view"}),
        ("optics", {"ifname": "x", "extra": "y"}),
        ("version", {"ifname": "Gi0/1"}),  # a parameter the command does not declare
    ],
)
def test_refused_before_anything_is_sent(key: str, params: dict[str, str] | None) -> None:
    with pytest.raises(CliRefusedError):
        build_command(spec(), key, params)


def test_guard_lets_only_session_setup_quit_and_the_built_line_through() -> None:
    s = spec()
    allowed = {"display version"}
    assert guard_line(s, "display version", allowed) == "display version"
    assert guard_line(s, "screen-length 0 temporary", allowed)
    assert guard_line(s, "quit", allowed)
    for bad in (
        "system-view",
        "reboot",
        "display version | include a",
        "display other",
        "display version\r",
    ):
        with pytest.raises(CliRefusedError):
            guard_line(s, bad, allowed)


def test_schema_rejects_non_read_commands_and_unsafe_setup() -> None:
    for command in ("system-view", "reset saved-configuration", "undo shutdown", "show version"):
        with pytest.raises(ValidationError):
            spec(allowed={"bad": {"command": command}})
    with pytest.raises(ValidationError):
        spec(allowed={"bad": {"command": "display version | include x"}})
    with pytest.raises(ValidationError):
        spec(session_setup=["system-view"])
    with pytest.raises(ValidationError):  # placeholder without a declared type
        spec(allowed={"bad": {"command": "display interface {ifname}"}})
    with pytest.raises(ValidationError):
        spec(allowed={"bad": {"command": "display interface {x}", "params": {"x": "free_text"}}})


def test_every_shipped_profile_cli_block_is_read_only() -> None:
    cli_profiles = [p for p in load_catalog(default_profiles_dir()).profiles if p.cli]
    assert {p.id for p in cli_profiles} >= {
        "huawei-vrp",
        "cisco-iosxr",
        "cisco-iosxe",
        "raisecom-ros",
    }
    for profile in cli_profiles:
        assert profile.cli is not None
        assert "lldp_neighbors" in profile.cli.allowed
        for item in profile.cli.allowed.values():
            assert item.command.startswith(profile.cli.read_verb + " ")
