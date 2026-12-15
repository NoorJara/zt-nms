"""Subsystem verdicts of the self-health API (pure)."""

from ztnms.modules.selfhealth import health as h


def test_poller() -> None:
    ok = {"monitored_items": 50, "last_cycle_age_s": 20, "lag_cycles": 0.5, "unreachable_nodes": 2}
    assert h.judge("poller", ok) == ("ok", [])
    # the age and lag of the recorded cycles decide nothing: «selfhealth.work» does (ADR-093)
    assert h.judge("poller", {**ok, "last_cycle_age_s": 400, "lag_cycles": 9.0}) == ("ok", [])
    status, why = h.judge("poller", {**ok, "unreachable_nodes": 10})
    assert status == "degraded"
    assert "10 nodos" in why[0]


def test_db_trapd_discovery_and_no_data() -> None:
    assert h.judge("db", {"connections_pct": 59.9})[0] == "ok"
    assert h.judge("db", {"connections_pct": 79.9})[0] == "warning"
    assert h.judge("db", {"connections_pct": 80.1})[0] == "degraded"
    assert h.judge("discovery", {"pending": 5, "running": 1})[0] == "ok"
    assert h.judge("poller", {}) == ("unknown", ["sin datos todavía"])


def test_warning_is_half_way_to_degraded() -> None:
    base = {"monitored_items": 5, "last_cycle_age_s": 10, "unreachable_nodes": 0}
    assert h.judge("poller", {**base, "unreachable_nodes": 6})[0] == "warning"
    assert h.judge("db", {"connections_pct": 65})[0] == "warning"
    assert h.judge("db", {"connections_pct": 10, "slow_queries": 4})[0] == "warning"
    # degraded reasons come first and keep the warnings after them
    assert h.judge("db", {"notify_queue_pct": 0.0})[0] == "ok"
    assert h.judge("db", {"notify_queue_pct": 6})[0] == "warning"
    status, why = h.judge("db", {"notify_queue_pct": 25})
    assert status == "degraded"
    assert "NOTIFY" in why[0]


def test_silence_is_not_a_fault_and_a_dead_receiver_is() -> None:
    up = {"expected_sources": 3, "stats_age_s": 20, "listening": 1, "silent_s": 100}
    assert h.judge("trapd", up) == ("ok", [])
    assert h.quiet_receiver(up) is None
    quiet = {**up, "silent_s": 4000}
    assert h.judge("trapd", quiet) == ("ok", [])  # up and listening: never an alarm
    assert "Sin traps hace 67 min" in (h.quiet_receiver(quiet) or "")
    assert "Ningún nodo" in (h.quiet_receiver({**quiet, "expected_sources": 0}) or "")
    # down or deaf: degraded, whether or not some node could send traps
    for sources in (3, 0):
        for broken, said in (
            ({"stats_age_s": 61}, "no reporta hace 61 s"),
            ({"stalled_s": 90}, "atascado"),
            ({"failing": 3}, "no pudo procesarlos"),
            ({"dropped_per_min": 2}, "cola de entrada"),
            ({"stats_age_s": 9999, "listening": 0}, "en los últimos 15 min"),
            ({"listening": 0}, "no está escuchando"),
        ):
            m = {**quiet, "expected_sources": sources, **broken}
            status, why = h.judge("trapd", m)
            assert status == "degraded"
            assert said in why[0]
            assert h.quiet_receiver(m) is None


def test_what_is_not_known_yet_is_neither_healthy_nor_broken() -> None:
    starting = {"stats_age_s": 9999, "starting": 1, "silent_s": 9999, "expected_sources": 2}
    assert h.judge("trapd", starting)[0] == "unknown"
    assert h.quiet_receiver(starting) is None
    old = {"stats_age_s": 10, "listening": -1, "silent_s": 900}
    assert h.judge("trapd", old)[0] == "ok"
    assert "reporta" in (h.quiet_receiver(old) or "")  # an older receiver: not "listening"
    assert h.judge("trapd", {**old, "failing": 2, "stalled_s": 30})[0] == "ok"
