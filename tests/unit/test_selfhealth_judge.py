"""Subsystem verdicts of the self-health API (pure)."""

from ztnms.modules.selfhealth import health as h


def test_poller() -> None:
    ok = {"monitored_items": 50, "last_cycle_age_s": 20, "lag_cycles": 0.5, "unreachable_nodes": 2}
    assert h.judge("poller", ok) == ("ok", [])
    status, why = h.judge("poller", {**ok, "lag_cycles": 2.5})
    assert status == "degraded"
    assert "2.5 ciclos" in why[0]
    assert (
        h.judge("poller", {**ok, "lag_cycles": 2.0})[0] == "warning"
    )  # the limit itself: not degraded
    assert h.judge("poller", {**ok, "last_cycle_age_s": 400})[0] == "degraded"
    # a poller with nothing to poll is idle, not dead
    assert h.judge("poller", {**ok, "monitored_items": 0, "last_cycle_age_s": 9999})[0] == "ok"
    status, why = h.judge("poller", {**ok, "unreachable_nodes": 10})
    assert status == "degraded"
    assert "10 nodos" in why[0]


def test_db_trapd_discovery_and_no_data() -> None:
    assert h.judge("db", {"connections_pct": 59.9})[0] == "ok"
    assert h.judge("db", {"connections_pct": 79.9})[0] == "warning"
    assert h.judge("db", {"connections_pct": 80.1})[0] == "degraded"
    quiet = {"expected_sources": 3, "stats_age_s": 20, "silent_s": 100}
    assert h.judge("trapd", quiet)[0] == "ok"
    status, why = h.judge("trapd", {**quiet, "silent_s": 400})
    assert (status, "min" in why[0]) == ("degraded", True)
    assert h.judge("trapd", {**quiet, "stats_age_s": 400})[0] == "degraded"
    # nobody could send traps: silence is normal
    assert h.judge("trapd", {**quiet, "expected_sources": 0, "silent_s": 9999})[0] == "ok"
    assert h.judge("discovery", {"pending": 5, "running": 1})[0] == "ok"
    assert h.judge("poller", {}) == ("unknown", ["sin datos todavía"])


def test_warning_is_half_way_to_degraded() -> None:
    base = {"monitored_items": 5, "last_cycle_age_s": 10, "lag_cycles": 1.5, "unreachable_nodes": 0}
    status, why = h.judge("poller", base)
    assert (status, "1.5 ciclos" in why[0]) == ("warning", True)
    assert h.judge("poller", {**base, "lag_cycles": 1.0})[0] == "ok"
    assert h.judge("poller", {**base, "lag_cycles": 2.5})[0] == "degraded"
    assert h.judge("poller", {**base, "lag_cycles": 0, "unreachable_nodes": 6})[0] == "warning"
    assert h.judge("db", {"connections_pct": 65})[0] == "warning"
    assert h.judge("db", {"connections_pct": 10, "slow_queries": 4})[0] == "warning"
    quiet = {"expected_sources": 2, "stats_age_s": 10, "silent_s": 200}
    assert h.judge("trapd", quiet)[0] == "warning"
    # degraded reasons come first and keep the warnings after them
    status, why = h.judge("poller", {**base, "lag_cycles": 3.0, "unreachable_nodes": 6})
    assert status == "degraded"
    assert "ciclos" in why[0]
    assert "inalcanzables" in why[1]


def test_notify_queue_levels() -> None:
    assert h.judge("db", {"notify_queue_pct": 0.0})[0] == "ok"
    assert h.judge("db", {"notify_queue_pct": 6})[0] == "warning"
    status, why = h.judge("db", {"notify_queue_pct": 25})
    assert status == "degraded"
    assert "NOTIFY" in why[0]
