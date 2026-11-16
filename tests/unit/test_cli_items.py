"""Piece C2: validation and extraction of items read from a CLI output (no network)."""

import pytest

from ztnms.core import cli_items
from ztnms.core.cli_spec import AllowedCommand, CliSpec
from ztnms.core.custom_items import CustomItemError

SPEC = CliSpec(
    read_verb="display",
    prompt_regex=r"<.+>$",
    config_prompt_regex=r"\[.+\]$",
    allowed={
        "ldp": AllowedCommand(command="display mpls ldp session", why="LDP sessions"),
        "iface": AllowedCommand(
            command="display interface {name}", params={"name": "interface"}, why="one interface"
        ),
    },
)
OUT = """ PeerID             Status      LAM  SsnRole  SsnAge       KASent/Rcv
 198.18.0.1:0       Operational DU   Passive  0001:11:52   8610/8611
 198.18.0.2:0       Operational DU   Passive  0001:11:50   8602/8604
TOTAL: 2 Session(s) Found.
"""


def _ok(**kw: str) -> cli_items.CliItemSpec:
    base = {"name": "LDP total", "key": "ldp", "regex": r"TOTAL:\s+(\d+)", "mode": "valor",
            "value_type": "gauge", "unit": "", "interval": "300"}  # fmt: skip
    base.update(kw)
    return cli_items.validate(SPEC, base["name"], base["key"], base["regex"], base["mode"],
                              base["value_type"], base["unit"], base["interval"])  # fmt: skip


def test_only_commands_of_the_list_without_parameters_are_offered() -> None:
    assert list(cli_items.offered(SPEC)) == ["ldp"]
    assert cli_items.offered(None) == {}


def test_validation_refuses_what_is_not_allowed() -> None:
    assert _ok().metric_key == "custom.ldp_total"
    for bad in (
        {"key": "iface"},  # needs a parameter
        {"key": "reboot"},  # not in the list
        {"interval": "60"},  # under the CLI minimum
        {"regex": ""},
        {"regex": "("},
        {"regex": r"(\d+)" * 100},  # too long
        {"regex": r"(a+)+$"},  # catastrophic backtracking
        {"regex": r"(\d)\1"},  # back-reference
        {"regex": r"TOTAL"},  # «valor» needs a group
        {"mode": "contar", "value_type": "text", "regex": "x"},
        {"name": "  "},
    ):
        with pytest.raises(CustomItemError):
            _ok(**bad)


def test_extraction_value_count_and_text() -> None:
    assert cli_items.extract(OUT, r"TOTAL:\s+(\d+)", "valor", "gauge") == 2.0
    assert cli_items.extract(OUT, r"Operational", "contar", "gauge") == 2.0
    assert cli_items.extract(OUT, r"TOTAL:\s+\d+\s+(\w+)", "valor", "text") == "Session"
    assert cli_items.extract(OUT, r"NOPE(\d+)", "valor", "gauge") is None
    with pytest.raises(CustomItemError):
        cli_items.extract(OUT, r"PeerID\s+(\w+)", "valor", "gauge")  # not a number


def test_the_regex_only_sees_a_bounded_output() -> None:
    """Audit #3: the length of what a configurable regex runs on is bounded (200,000 characters).
    The TIME of the evaluation is not bounded: only the shape checks (length, nested repetitions,
    back references) protect the poller's loop, and that remains pending."""
    from ztnms.core.cli_items import MAX_OUTPUT_CHARS, extract

    far = "x" * (MAX_OUTPUT_CHARS + 10) + "\nTOTAL: 9\n"
    assert extract(far, r"TOTAL:\s+(\d+)", "valor", "gauge") is None
    assert extract("TOTAL: 9\n" + far, r"TOTAL:\s+(\d+)", "valor", "gauge") == 9.0
