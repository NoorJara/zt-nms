"""The backoff state machine (M16, ADR-080): pure, no database."""

import random
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from ztnms.modules.poller.backoff import Availability as A  # noqa: N817
from ztnms.modules.poller.backoff import (
    Backoff,
    classify,
    gap_cycles,
    multiplier,
    push_slot,
)
from ztnms.modules.poller.runner import advance_slot, phase_offset
from ztnms.modules.snmp.client import ErrorKind

P = Backoff(after=3, max_cycles=8)


def state(fails: int, **kw: object) -> A:
    base: dict[str, object] = {"answered": False, "failure_kind": ErrorKind.TIMEOUT}
    return classify(fail_count=fails, policy=P, **{**base, **kw})  # type: ignore[arg-type]


def test_every_state_is_reachable_and_kept_apart() -> None:
    assert state(0, answered=True, failure_kind=None) is A.REACHABLE
    assert state(1) is A.TRANSIENT
    assert state(2) is A.TRANSIENT
    assert state(3) is A.UNREACHABLE
    assert state(40) is A.UNREACHABLE
    assert state(5, alive_elsewhere=True) is A.ALIVE_ELSEWHERE
    assert state(1, failure_kind=ErrorKind.AUTH_FAILURE) is A.CREDENTIAL
    assert state(9, failure_kind=ErrorKind.NO_ACCESS) is A.CREDENTIAL
    assert state(9, in_window=False) is A.OUT_OF_WINDOW
    assert state(9, in_maintenance=True) is A.MAINTENANCE
    assert len({s.value for s in A}) == 7


def test_a_device_that_answered_with_an_error_is_not_silent() -> None:
    for kind in (ErrorKind.PROTOCOL, ErrorKind.ERROR_STATUS):
        assert state(9, failure_kind=kind) is A.REACHABLE


def test_an_isolated_timeout_never_backs_off_or_marks_unreachable() -> None:
    assert state(1) is A.TRANSIENT
    assert multiplier(A.TRANSIENT, 1, P) == 1
    with pytest.raises(ValueError, match="aislado"):
        Backoff(after=1)


def test_only_unreachable_backs_off_the_rest_keep_the_normal_cadence() -> None:
    for s in A:
        if s is not A.UNREACHABLE:
            assert multiplier(s, 50, P) == 1, s
            assert gap_cycles("10.0.0.1", s, 50, P) == 1, s


def test_gaps_double_up_to_the_configurable_cap() -> None:
    assert [multiplier(A.UNREACHABLE, n, P) for n in range(3, 9)] == [2, 4, 8, 8, 8, 8]
    assert multiplier(A.UNREACHABLE, 3, Backoff(3, 4)) == 2
    assert multiplier(A.UNREACHABLE, 9, Backoff(3, 4)) == 4
    assert multiplier(A.UNREACHABLE, 9, Backoff(3, 1)) == 1  # 1 turns it off


def test_host_gap_is_deterministic_bounded_and_spread() -> None:
    hosts = [f"198.18.{i // 250}.{i % 250 + 1}" for i in range(600)]
    first = [gap_cycles(h, A.UNREACHABLE, 5, P) for h in hosts]
    assert first == [gap_cycles(h, A.UNREACHABLE, 5, P) for h in hosts]
    assert set(first) == {8}  # at the cap there is no room for the extra cycle
    wide = [gap_cycles(h, A.UNREACHABLE, 5, Backoff(3, 16)) for h in hosts]
    assert all(8 <= g <= 16 for g in wide)
    assert len(set(wide)) >= 3


def test_pushed_deadlines_stay_on_the_nominal_grid_without_drift() -> None:
    """Whatever the completion time of a read, the next deadline is first_due + k * interval."""
    rng = random.Random(7)  # noqa: S311
    first = datetime(2026, 11, 23, 12, 0, 0, tzinfo=UTC)
    for interval in (30, 60, 300):
        slot = first
        for _ in range(500):
            done = slot + timedelta(seconds=rng.uniform(0, 3 * interval))  # a late, uneven read
            slot, _ = advance_slot(slot + timedelta(seconds=interval), done, interval)
            gap = rng.choice([1, 1, 2, 4, 8])
            slot = push_slot(slot, interval, gap)
            assert (slot - first).total_seconds() % interval == 0


def test_a_mass_outage_does_not_probe_all_at_once() -> None:
    """600 hosts that went silent together: their probes land on different cycles and, inside a
    cycle, on the hosts' own deterministic phase offsets, so no second gets a burst."""
    hosts = [f"198.18.{i // 250}.{i % 250 + 1}" for i in range(600)]
    cycle = Counter(gap_cycles(h, A.UNREACHABLE, 5, Backoff(3, 16)) for h in hosts)
    assert len(cycle) >= 3
    assert max(cycle.values()) < 0.6 * len(hosts)
    second = Counter(phase_offset(h, "snmp", 60) for h in hosts)
    assert max(second.values()) <= 4 * len(hosts) / 58
