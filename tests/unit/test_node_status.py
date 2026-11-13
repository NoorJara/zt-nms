"""Severity and formatting of the node status tiles (pure parts)."""

from ztnms.core import node_status as ns


def test_generic_levels() -> None:
    assert [ns.severity("cpu", v) for v in (10, 84.9, 85, 94.9, 95, 100)] == [
        "ok", "ok", "warn", "warn", "down", "down",
    ]  # fmt: skip
    assert [ns.severity("mem", v) for v in (50, 90, 97)] == ["ok", "warn", "down"]
    assert [ns.severity("temp", v) for v in (30, 65, 80)] == ["ok", "warn", "down"]


def test_the_sensors_own_limits_win_for_temperature() -> None:
    limits = {"warn_high": 50, "alarm_high": 60}
    assert ns.severity("temp", 49, limits) == "ok"
    assert ns.severity("temp", 55, limits) == "warn"
    assert ns.severity("temp", 60, limits) == "down"
    assert ns.severity("temp", 55, {"warn_high": 70}) == "ok"  # missing alarm: generic critical 80
    assert ns.severity("cpu", 90, {"warn_high": 95}) == "warn"  # limits only apply to temperature


def test_uptime_format() -> None:
    assert ns.format_uptime(59) == "0 min"
    assert ns.format_uptime(60 * 45) == "45 min"
    assert ns.format_uptime(3600 * 5 + 60 * 7) == "5 h 7 min"
    assert ns.format_uptime(86400 * 31 + 3600 * 3) == "31 d 3 h"


def test_pool_total_from_size_or_used_plus_free() -> None:
    assert ns._total({"size": 4096000}, 1000) == 4096000.0  # HOST-RESOURCES
    assert ns._total({"free": 500}, 1500) == 2000.0  # Cisco pool: used + free at discovery
    assert ns._total({"free": 500}, None) is None
    assert ns._total({}, 10) is None
    assert ns._total(None, 10) is None
