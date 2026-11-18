"""Audit pending (ADR-049): the time a CLI item's regular expression takes is bounded. A pattern the
static checks let through but that backtracks without end is killed after the limit, and the normal
cases still work."""

import time

import pytest

from ztnms.core import cli_items
from ztnms.core.custom_items import CustomItemError


def test_a_pattern_that_passes_the_static_checks_but_backtracks_is_cut_off() -> None:
    pattern = r"^(a|aa)+$"  # no nested quantifier inside the group: check_regex accepts it
    cli_items.check_regex(pattern, "contar")
    output = "a" * 60 + "b"  # exponential for the backtracking engine
    started = time.monotonic()
    with pytest.raises(CustomItemError, match="tardó más de"):
        cli_items.extract_bounded(output, pattern, "contar", "gauge", timeout_s=1.5)
    assert time.monotonic() - started < 6  # killed, not left running


def test_normal_expressions_give_the_same_result_bounded() -> None:
    output = "cpu usage: 37 percent\nmem usage: 51 percent\n"
    assert cli_items.extract_bounded(output, r"cpu usage: (\d+)", "valor", "gauge") == 37.0
    assert cli_items.extract_bounded(output, r"usage", "contar", "gauge") == 2.0
    assert cli_items.extract_bounded(output, r"disk (\d+)", "valor", "gauge") is None
    assert cli_items.extract_bounded(output, r"cpu usage: (\w+)", "valor", "text") == "37"


def test_errors_keep_their_message_and_the_static_refusals_do_not_spawn() -> None:
    with pytest.raises(CustomItemError, match="no es un número"):
        cli_items.extract_bounded("cpu: abc", r"cpu: (\w+)", "valor", "gauge")
    with pytest.raises(CustomItemError, match="demasiado"):
        cli_items.extract_bounded("x", r"(a+)+", "contar", "gauge")  # refused before any process
