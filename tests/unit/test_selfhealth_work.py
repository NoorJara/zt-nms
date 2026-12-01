"""The collection decision (ADR-093): when an item is due and how an incident opens and ends."""

from datetime import UTC, datetime, timedelta
from typing import Any

from ztnms.core import weekly
from ztnms.modules.selfhealth import work

T = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return T + timedelta(seconds=seconds)


def test_a_read_is_due_at_its_slot_plus_its_phase() -> None:
    assert work.deadline(at(0), 300, None) == at(0)
    assert work.deadline(at(0), 300, 177) == at(177)
    # an item activated later waits for its phase in the interval where it arrived
    assert work.deadline(at(0), 300, 177, since=at(1000)) == at(1077)
    assert work.deadline(at(0), 300, 177, since=at(1100)) == at(1100)


def test_a_closed_window_moves_the_deadline_to_its_opening() -> None:
    window = weekly.parse("1,2,3,4,5,6,7 13:00-14:00 UTC")
    assert work.deadline(at(0), 300, None, window) == at(3600)
    assert work.deadline(at(0), 300, 10, window) == at(3610)


def facts(
    *, overdue: bool = False, silent: bool = False, valid_at: datetime | None = None,
    items: int = 1, now: datetime = T, signal: int | None = -400, read: bool = True,
) -> work.Assessment:  # fmt: skip
    lane = work.Lane("0/1", "snmp", items=items)
    if overdue:
        lane.overdue.append(
            {"node": "n (198.18.0.1)", "node_id": 1, "metric": "sys.uptime", "instance": "",
             "interval_s": 300, "due_at": at(-200).isoformat(),
             "last_attempt_at": at(-500).isoformat() if read else None}
        )  # fmt: skip
    if valid_at:
        lane.last_valid_at = valid_at
        lane.last_valid = {"node": "n", "metric": "sys.uptime", "instance": "",
                           "at": valid_at.isoformat(), "value": "5", "unit": "s"}  # fmt: skip
    shard: dict[str, Any] = {
        "shard": "0/1", "silent": silent, "cycle_at": None,
        "heartbeat_at": None if signal is None else at(signal).isoformat(),
    }  # fmt: skip
    return work.Assessment(now, [lane], [shard], [1] if items else [])


def test_the_lane_says_which_of_the_four_situations_it_is_in() -> None:
    lane = work.Lane("0/1", "snmp")
    assert lane.state == work.IDLE
    lane.items = 2
    assert lane.state == work.WAITING
    lane.failed.append({})
    assert lane.state == work.FAILED
    lane.overdue.append({})
    assert lane.state == work.OVERDUE


def test_one_incident_from_detection_to_a_proven_recovery() -> None:
    assert work.step(facts(valid_at=at(-30)), None) == (None, "")
    opened, change = work.step(facts(overdue=True), None)
    assert change == "opened"
    assert opened is not None
    assert opened["degraded_since"] == at(-110).isoformat()  # due, plus the 90 s margin
    assert opened["expected_read_at"] == at(-200).isoformat()
    assert opened["detected_at"] == T.isoformat()
    assert opened["lanes"] == ["0/1:snmp"]
    # still late: the same incident, nothing new to announce
    same, change = work.step(facts(overdue=True, now=at(60)), opened)
    assert change == ""
    # nothing late any more, but no sample after the detection: still open
    waiting, change = work.step(facts(valid_at=at(-30), now=at(120)), same)
    assert change == ""
    assert waiting is not None
    assert waiting["status"] == "open"
    assert "falta una muestra válida" in waiting["waiting"][0]
    verdict = work.verdict(facts(valid_at=at(-30), now=at(120)), waiting)
    assert verdict.degraded
    assert "pendientes de confirmar" in verdict.reasons[0]
    done, change = work.step(facts(valid_at=at(100), now=at(180)), waiting)
    assert change == "recovered"
    assert done is not None
    assert "muestra válida de sys.uptime" in done["evidence"][0]
    assert not work.verdict(facts(valid_at=at(100), now=at(240)), done).degraded
    _, change = work.step(facts(overdue=True, now=at(900)), done)
    assert change == "opened"


def test_a_silent_collector_degrades_and_work_that_disappears_is_not_a_recovery() -> None:
    opened, change = work.step(facts(silent=True), None)
    assert change == "opened"
    assert opened is not None
    assert "no da señal" in opened["reasons"][0]
    assert "zt-poller" in opened["first_check"]
    gone, change = work.step(facts(items=0, now=at(60)), opened)
    assert change == "closed"
    assert gone is not None
    assert gone["evidence"] == []


def test_since_when_is_only_said_when_a_saved_fact_dates_it() -> None:
    silent, _ = work.step(facts(silent=True), None)
    assert silent is not None
    assert silent["signals"] == [{"shard": "0/1", "last_signal_at": at(-400).isoformat()}]
    assert silent["degraded_since"] == at(-100).isoformat()  # five minutes after the last signal
    assert silent["expected_read_at"] is None
    assert "sin señal" in silent["since_basis"]
    assert silent["detected_at"] == T.isoformat()
    never, _ = work.step(facts(silent=True, signal=None), None)
    assert never is not None
    assert (never["degraded_since"], never["since_basis"]) == (None, "")
    unread, _ = work.step(facts(overdue=True, read=False), None)
    assert unread is not None
    assert unread["degraded_since"] is None  # never read: nothing dates the start
    assert unread["expected_read_at"] == at(-200).isoformat()
    # a read falling due after the detection is added without moving the start
    later, change = work.step(facts(silent=True, overdue=True, now=at(60)), silent)
    assert change == ""
    assert later is not None
    assert later["expected_read_at"] == at(-200).isoformat()
    assert later["degraded_since"] == silent["degraded_since"]
    assert later["detected_at"] == silent["detected_at"]
