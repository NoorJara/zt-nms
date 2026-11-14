"""Subsystem verdicts of the self-health API (pure)."""

from ztnms.modules.selfhealth import health as h


def test_poller() -> None:
    ok = {"monitored_items": 50, "last_cycle_age_s": 20, "lag_cycles": 0.5, "unreachable_nodes": 2}
    assert h.judge("poller", ok) == ("ok", [])
    status, why = h.judge("poller", {**ok, "lag_cycles": 2.5})
    assert status == "degraded"
    assert "2.5 ciclos" in why[0]
    assert h.judge("poller", {**ok, "lag_cycles": 2.0})[0] == "ok"  # the limit itself is fine
    assert h.judge("poller", {**ok, "last_cycle_age_s": 400})[0] == "degraded"
    # a poller with nothing to poll is idle, not dead
    assert h.judge("poller", {**ok, "monitored_items": 0, "last_cycle_age_s": 9999})[0] == "ok"
    status, why = h.judge("poller", {**ok, "unreachable_nodes": 10})
    assert status == "degraded"
    assert "10 nodos" in why[0]


def test_db_trapd_discovery_and_no_data() -> None:
    assert h.judge("db", {"connections_pct": 79.9})[0] == "ok"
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
